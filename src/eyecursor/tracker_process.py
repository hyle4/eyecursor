# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Tracking worker lifecycle and its JSON-lines protocol, exposed as Qt signals."""

import json
import logging
import math
import sys
from collections.abc import Callable, Mapping
from typing import Any

from PySide6.QtCore import QObject, QProcess, QTimer, Signal

from eyecursor.sonar import GazeSample

log = logging.getLogger(__name__)

MAX_LINE_BYTES = 65536
STOP_TERMINATE_MS = 1000
STOP_KILL_MS = 2000
TrackerEvent = tuple[str, Any]


class EventShapeError(ValueError):
    """A recognised tracker event whose fields are missing or have the wrong type."""


def _number(value: object, name: str) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)) or not math.isfinite(value):
        raise EventShapeError(f'{name} must be a finite number')
    return float(value)


def _integer(value: object, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int):
        raise EventShapeError(f'{name} must be an integer')
    return value


def _text(value: object, name: str) -> str:
    if not isinstance(value, str):
        raise EventShapeError(f'{name} must be text')
    return value


def _mapping(value: object, name: str) -> Mapping[str, Any]:
    if not isinstance(value, dict):
        raise EventShapeError(f'{name} must be an object')
    return value


def _sample(message: Mapping[str, Any]) -> GazeSample:
    raw = _mapping(message.get('sample'), 'sample')
    unknown = set(raw) - {'timestamp', 'x', 'y', 'valid', 'blink', 'uncertainty'}
    if unknown:
        raise EventShapeError(f'unknown sample fields: {sorted(unknown)}')
    flags = {}
    for flag in ('valid', 'blink'):
        if flag in raw and not isinstance(raw[flag], bool):
            raise EventShapeError(f'{flag} must be true or false')
        flags[flag] = raw.get(flag, False)
    if 'timestamp' not in raw:
        raise EventShapeError('sample needs a timestamp')
    return GazeSample(
        timestamp=_number(raw['timestamp'], 'timestamp'),
        x=_number(raw.get('x', 0), 'x'),
        y=_number(raw.get('y', 0), 'y'),
        valid=flags['valid'],
        blink=flags['blink'],
        uncertainty=_number(raw.get('uncertainty', 80), 'uncertainty'),
    )


def _calibration(message: Mapping[str, Any]) -> dict[str, Any]:
    raw = _mapping(message.get('progress'), 'progress')
    point = raw.get('point')
    if not isinstance(point, (list, tuple)) or len(point) != 2:
        raise EventShapeError('point must be two numbers')
    return {
        'point': (_number(point[0], 'point'), _number(point[1], 'point')),
        'phase': _text(raw.get('phase'), 'phase'),
        'message': _text(raw.get('message'), 'message'),
        'completed': _integer(raw.get('completed'), 'completed'),
        'total': _integer(raw.get('total'), 'total'),
        'samples': _integer(raw.get('samples'), 'samples'),
    }


def _camera_status(message: Mapping[str, Any]) -> tuple[str, str]:
    state = message.get('state', '')
    return _text(state, 'state'), _text(message.get('message'), 'message')


def _metrics(message: Mapping[str, Any]) -> tuple[float, float]:
    return _number(message.get('fps'), 'fps'), _number(message.get('frame_age_ms'), 'frame_age_ms')


_PARSERS: dict[str, Callable[[Mapping[str, Any]], Any]] = {
    'sample': _sample,
    'calibration': _calibration,
    'calibrated': lambda m: dict(_mapping(m.get('quality'), 'quality')),
    'camera_status': _camera_status,
    'metrics': _metrics,
    'error': lambda m: _text(m.get('message'), 'message'),
    'status': lambda m: _text(m.get('message'), 'message'),
}


def parse_line(line: bytes) -> TrackerEvent | None:
    """Decode one stdout line.

    Returns ``None`` for informational output (not JSON, not an object, or an unknown kind).
    Raises ``EventShapeError`` when a known event is malformed. Never raises anything else.
    """
    try:
        message = json.loads(line)
    except (ValueError, RecursionError):
        return None  # Dependency informational stdout (or a pathological line) is not an event.
    if not isinstance(message, dict):
        return None
    kind = message.get('kind')
    if not isinstance(kind, str) or kind not in _PARSERS:
        return None
    try:
        return kind, _PARSERS[kind](message)
    except OverflowError as exc:  # Integers too large for a float.
        raise EventShapeError(f'{kind} has a number out of range') from exc


class LineBuffer:
    """Accumulates stdout bytes and yields complete lines, bounding any single line."""

    def __init__(self, limit: int = MAX_LINE_BYTES) -> None:
        self.limit = limit
        self.pending = bytearray()

    def clear(self) -> None:
        self.pending.clear()

    def feed(self, data: bytes) -> tuple[list[bytes], bool]:
        """Return the complete lines and whether any line exceeded the limit.

        Complete lines are always drained first, so a backlog of valid output is never
        mistaken for a runaway line; only the unterminated tail is size-checked.
        """
        self.pending.extend(data)
        *lines, tail = bytes(self.pending).split(b'\n')
        self.pending[:] = tail
        overflow = len(tail) > self.limit or any(len(line) > self.limit for line in lines)
        if overflow:
            self.pending.clear()
        return [line for line in lines if len(line) <= self.limit], overflow


class TrackerProcess(QObject):
    """Owns the tracking worker QProcess and turns its JSON lines into typed signals."""

    sample = Signal(object)
    calibration = Signal(object)
    calibrated = Signal(object)
    camera_status = Signal(str, str)
    metrics = Signal(float, float)
    status = Signal(str)
    error = Signal(str)
    diagnostics = Signal(str)
    restart_ready = Signal()
    stopped_unexpectedly = Signal()

    def __init__(self, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.process = QProcess(self)
        self.buffer = LineBuffer()
        self.stopping = False
        self.pending_restart = False
        self.closed = False
        self.generation = 0
        self.process.readyReadStandardOutput.connect(self.read_output)
        self.process.readyReadStandardError.connect(self.read_errors)
        self.process.finished.connect(self.handle_finished)
        self.process.errorOccurred.connect(
            lambda _: self.error.emit('Tracking process could not start')
        )

    def is_running(self) -> bool:
        return self.process.state() == QProcess.ProcessState.Running

    def is_idle(self) -> bool:
        return self.process.state() == QProcess.ProcessState.NotRunning

    def start(
        self,
        *,
        camera: int,
        geometry: Mapping[str, Any],
        cutoff: float,
        beta: float,
        check_only: bool,
    ) -> None:
        self.buffer.clear()
        self.stopping = False
        self.generation += 1
        arguments = [
            '-m',
            'eyecursor.tracking_worker',
            '--camera',
            str(camera),
            '--geometry',
            json.dumps(dict(geometry)),
            '--cutoff',
            str(cutoff),
            '--beta',
            str(beta),
        ]
        if check_only:
            arguments.append('--check-only')
        self.process.start(sys.executable, arguments)

    def send(self, name: str, **data: Any) -> None:
        """Write one JSON command line to a running worker."""
        if self.is_running():
            self.process.write((json.dumps({'name': name, **data}) + '\n').encode())

    def stop(self, restart: bool = False, blocking: bool = False) -> None:
        """Ask the worker to stop; escalate to terminate/kill without blocking the GUI."""
        self.stopping = True
        self.pending_restart = restart
        if self.is_idle():
            return
        self.send('stop')
        if blocking:
            self._stop_blocking()
            return
        generation = self.generation

        def escalate(method: str) -> None:
            if self.generation == generation and not self.is_idle():
                getattr(self.process, method)()

        QTimer.singleShot(STOP_TERMINATE_MS, lambda: escalate('terminate'))
        QTimer.singleShot(STOP_KILL_MS, lambda: escalate('kill'))

    def _stop_blocking(self) -> None:
        if not self.process.waitForFinished(1200):
            self.process.terminate()
            if not self.process.waitForFinished(500):
                self.process.kill()
                self.process.waitForFinished(500)

    def close(self) -> None:
        """Final blocking stop; no further events or restarts are reported."""
        self.closed = True
        self.stop(blocking=True)

    def read_output(self) -> None:
        data = bytes(self.process.readAllStandardOutput().data())
        if self.stopping or self.closed:
            return
        lines, overflow = self.buffer.feed(data)
        for line in lines:
            try:
                event = parse_line(line)
            except EventShapeError as exc:
                log.warning('Dropped malformed tracker event: %s', exc)
                continue
            if event is not None:
                self._emit(*event)
        if overflow:
            self.error.emit('Invalid tracker output')
            self.stop()

    def _emit(self, kind: str, payload: Any) -> None:
        arguments = payload if isinstance(payload, tuple) else (payload,)
        getattr(self, kind).emit(*arguments)

    def read_errors(self) -> None:
        text = bytes(self.process.readAllStandardError().data()).decode(errors='replace').strip()
        if text:
            self.diagnostics.emit(text[-1000:])

    def handle_finished(self, *_: object) -> None:
        if self.closed:
            return
        if self.pending_restart:
            self.pending_restart = False
            QTimer.singleShot(0, self.restart_ready.emit)
        elif not self.stopping:
            self.stopped_unexpectedly.emit()
