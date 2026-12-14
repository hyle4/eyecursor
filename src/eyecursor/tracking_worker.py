#!/usr/bin/env python3

# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Camera/estimation process. Its stdout is a bounded JSON event stream."""

import argparse
import contextlib
import json
import math
import os
import signal
import sys
import threading
import time
from collections import deque
from collections.abc import Callable, Sequence
from dataclasses import asdict
from typing import TYPE_CHECKING, Any, TextIO

from eyecursor.calibration import (
    TRAINING,
    CalibrationSession,
    profile_path,
    prune_profiles,
    quarantine_profile,
)
from eyecursor.camera import Camera, stable_device_id
from eyecursor.camera_check import CameraHealth
from eyecursor.filters import PointSmoother, check_beta, check_cutoff
from eyecursor.sonar import GazeSample

if TYPE_CHECKING:
    from eyecursor.tracker import FaceTracker

MAX_LINE = 8192
MAX_PENDING = 64
GEOMETRY_KEYS = ('name', 'width', 'height', 'scale', 'transform', 'x', 'y')
_emit_lock = threading.Lock()


def emit(kind: str, **data: Any) -> None:
    """Write one JSON event line; the control thread and the loop never interleave."""
    line = json.dumps({'kind': kind, **data}, allow_nan=False)
    with _emit_lock:
        print(line, flush=True)


class ProtocolError(ValueError):
    """A control line the worker cannot trust."""


class CommandInbox:
    """Thread-safe command hand-off from the control thread to the tracking loop.

    Commands drain in arrival order. Idempotent state commands (``configure``,
    ``camera_status``, ``pause_calibration``) each keep one slot holding only their
    latest value, placed at the position of that latest arrival. Dropping the
    superseded values is equivalent to applying them in order, because each only sets
    a value and nothing reads it in between. Slot commands never count toward the
    bound, so a flood of them cannot stop the worker. ``configure`` values are
    validated as they arrive: an invalid setting is reported (``take_rejection``)
    and never merged, so it cannot spoil a valid setting sent alongside or later.
    Other commands are queued up to ``limit``; ``calibrate`` repeats back-to-back
    collapse, and overflow is a protocol error.
    """

    SLOTS = frozenset({'configure', 'camera_status', 'pause_calibration'})

    def __init__(self, limit: int = MAX_PENDING) -> None:
        self._lock = threading.Lock()
        self._limit = limit
        self._sequence = 0
        self._slots: dict[str, tuple[int, dict[str, Any]]] = {}
        self._pending: deque[tuple[int, dict[str, Any]]] = deque()
        self._rejection: str | None = None
        self.accepted = 0

    def put(self, message: object) -> None:
        """Queue one decoded command; raises ProtocolError for anything malformed."""
        if not isinstance(message, dict):
            raise ProtocolError('Command must be a JSON object')
        name = message.get('name')
        if not isinstance(name, str):
            raise ProtocolError('Command has no name')
        with self._lock:
            self.accepted += 1
            if name == 'configure':
                self._put_configure(message)
            elif name in self.SLOTS:
                self._sequence += 1
                self._slots[name] = (self._sequence, message)
            elif name == 'calibrate' and self._pending and self._pending[-1][1]['name'] == name:
                self._sequence += 1
                self._pending[-1] = (self._sequence, message)
            elif len(self._pending) >= self._limit:
                raise ProtocolError('Too many pending commands')
            else:
                self._sequence += 1
                self._pending.append((self._sequence, message))

    def _put_configure(self, message: dict[str, Any]) -> None:
        merged = dict(self._slots['configure'][1]) if 'configure' in self._slots else {}
        changed = False
        for key, check in (
            ('cutoff', lambda value: check_cutoff('cutoff', value)),
            ('beta', check_beta),
        ):
            if message.get(key) is None:
                continue
            try:
                merged[key] = check(message[key])
            except ValueError as exc:
                self._rejection = str(exc)
            else:
                changed = True
        if changed:
            self._sequence += 1
            self._slots['configure'] = (self._sequence, {'name': 'configure', **merged})

    def take_rejection(self) -> str | None:
        """Reason for the latest invalid ``configure`` value since the last call, if any."""
        with self._lock:
            reason, self._rejection = self._rejection, None
        return reason

    def drain(self) -> list[dict[str, Any]]:
        """Take everything queued so far, in arrival order."""
        with self._lock:
            entries = [*self._pending, *self._slots.values()]
            self._pending.clear()
            self._slots.clear()
        return [message for _, message in sorted(entries, key=lambda entry: entry[0])]


def read_commands(
    stream: TextIO,
    inbox: CommandInbox,
    stopping: threading.Event,
    report: Callable[[str], None] = lambda message: emit('error', message=message),
) -> None:
    """Feed JSON-line commands into ``inbox``; any protocol violation fails closed."""
    try:
        while True:
            line = stream.readline(MAX_LINE + 1)
            if not line:
                break  # parent closed the pipe
            if len(line) > MAX_LINE:
                raise ProtocolError('Command too long')
            if not line.strip():
                continue
            data = json.loads(line)
            if isinstance(data, dict) and data.get('name') == 'stop':
                break
            inbox.put(data)
    except Exception as exc:
        report(f'Invalid tracker command: {type(exc).__name__}: {exc}')
    stopping.set()


def positive_float(text: str) -> float:
    """Argparse type: a finite number greater than zero."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f'{text!r} is not a number') from None
    if not math.isfinite(value) or value <= 0:
        raise argparse.ArgumentTypeError(f'{text!r} must be a finite number above 0')
    return value


def non_negative_float(text: str) -> float:
    """Argparse type: a finite number of zero or more."""
    try:
        value = float(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f'{text!r} is not a number') from None
    if not math.isfinite(value) or value < 0:
        raise argparse.ArgumentTypeError(f'{text!r} must be a finite number of 0 or more')
    return value


def camera_index(text: str) -> int:
    """Argparse type: a non-negative camera index."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f'{text!r} is not an integer') from None
    if value < 0:
        raise argparse.ArgumentTypeError('camera index must be 0 or more')
    return value


def write_report(session: CalibrationSession, tracker: Any) -> None:
    """Write aggregate calibration numbers where EYECURSOR_CALIBRATION_REPORT points.

    Opt-in developer diagnostics: never written unless the variable is set, and it holds
    only per-marker averages and spreads, never frames or a gaze trace.
    """
    destination = os.environ.get('EYECURSOR_CALIBRATION_REPORT')
    if not destination:
        return
    report = session.report()
    coef = getattr(tracker.model, 'coef', None)
    if coef is not None:
        # Per standardised unit: the iris and lids by their spread, the head per 0.05 rad.
        report['coef'] = [[round(float(v), 3) for v in row] for row in coef]
    try:
        with open(destination, 'a', encoding='utf-8') as stream:
            stream.write(json.dumps(report) + '\n')
    except OSError:
        pass


def geometry_arg(text: str) -> dict[str, Any]:
    """Argparse type: the display geometry JSON object."""
    try:
        geometry = json.loads(text)
    except ValueError as exc:
        raise argparse.ArgumentTypeError(f'geometry is not valid JSON: {exc}') from None
    if not isinstance(geometry, dict) or any(key not in geometry for key in GEOMETRY_KEYS):
        raise argparse.ArgumentTypeError(f'geometry needs {", ".join(GEOMETRY_KEYS)}')
    for key in ('width', 'height'):
        value = geometry[key]
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise argparse.ArgumentTypeError(f'geometry {key} must be a number')
        if not math.isfinite(value) or value <= 0:
            raise argparse.ArgumentTypeError(f'geometry {key} must be a finite number above 0')
    return geometry


def main(argv: Sequence[str] | None = None) -> int:
    """Run the worker until stopped; returns the process exit code."""
    parser = argparse.ArgumentParser()
    parser.add_argument('--camera', type=camera_index, default=0)
    parser.add_argument('--geometry', type=geometry_arg, required=True)
    parser.add_argument('--cutoff', type=positive_float, default=4.0)
    parser.add_argument('--beta', type=non_negative_float, default=0.5)
    parser.add_argument('--check-only', action='store_true')
    args = parser.parse_args(argv)
    geometry = args.geometry
    width, height = geometry['width'], geometry['height']
    stopping = threading.Event()
    inbox = CommandInbox()
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())

    threading.Thread(
        target=read_commands,
        args=(sys.stdin, inbox, stopping),
        name='eyecursor-tracker-control',
        daemon=True,
    ).start()
    camera = Camera(args.camera)
    tracker: FaceTracker | None = None
    try:
        camera.start()
        if stopping.is_set():
            return 0
        emit('status', message='Loading eye tracker')
        from eyecursor.tracker import FaceTracker as Tracker

        tracker = Tracker()
        first = camera.snapshot()
        if first is None:
            raise RuntimeError('No camera frame')
        frame = first[0]
        identity = {
            'camera': args.camera,
            'device': stable_device_id(args.camera),
            'capture': list(frame.shape[:2]),
            'display': {k: geometry[k] for k in ('name', 'width', 'height', 'scale', 'transform')},
        }
        profile = profile_path(identity)
        prune_profiles(profile.parent)
        reused = tracker.load(profile, identity)
        if tracker.profile_problem:
            emit('status', message=tracker.profile_problem)
        calibration: CalibrationSession | None = None
        calibration_requested = not args.check_only
        camera_status_enabled = True
        face_ready_since: float | None = None
        camera_health = CameraHealth()
        smoother = PointSmoother(args.cutoff, args.beta, width, height, asymmetric=False)
        last_sequence = 0
        last_status = last_camera_status = 0.0
        last_camera_state = ''
        while not stopping.is_set():
            now = time.monotonic()
            rejection = inbox.take_rejection()
            if rejection:
                emit('status', message=f'Smoothing setting ignored: {rejection}')
            for message in inbox.drain():
                name = message['name']
                if name == 'calibrate':
                    tracker.reset()
                    calibration = None
                    calibration_requested = True
                    camera_status_enabled = True
                    face_ready_since = None
                    reused = False
                    smoother.reset()
                elif name == 'camera_status':
                    camera_status_enabled = bool(message.get('value'))
                elif name == 'pause_calibration' and calibration:
                    calibration.set_paused(bool(message.get('value')), now)
                    emit('calibration', progress=asdict(calibration.progress()))
                elif name == 'configure':
                    try:
                        smoother.configure(message.get('cutoff'), message.get('beta'))
                    except ValueError as exc:
                        emit('status', message=f'Smoothing setting ignored: {exc}')
            if camera.error:
                raise RuntimeError(camera.error)
            snapshot = camera.snapshot()
            if snapshot is None or now - snapshot[1] > 1:
                camera_health.reset()
                face_ready_since = None
                if now - last_status >= 0.1:
                    emit('sample', sample=asdict(GazeSample(now)))
                    emit(
                        'camera_status',
                        state='unavailable',
                        face_visible=False,
                        message='Camera stopped sending images · retry the camera check',
                    )
                    last_camera_state = 'unavailable'
                    emit(
                        'metrics', fps=0, frame_age_ms=(now - snapshot[1]) * 1000 if snapshot else 0
                    )
                    last_status = now
                stopping.wait(0.01)
                continue
            if snapshot[2] == last_sequence:
                stopping.wait(0.005)
                continue
            frame, captured, last_sequence = snapshot
            if list(frame.shape[:2]) != identity['capture']:
                raise RuntimeError('Camera resolution changed; restart calibration')
            features, blink = tracker.features(frame)
            health = camera_health.observe(frame, features, blink, captured)
            report_health = (
                camera_status_enabled
                or health['state'] == 'blank'
                or last_camera_state in ('blank', 'unavailable')
            )
            if report_health and now - last_camera_status >= 0.25:
                emit('camera_status', **health)
                emit('metrics', fps=camera.fps, frame_age_ms=(time.monotonic() - captured) * 1000)
                last_camera_status = now
                last_camera_state = health['state']
            if calibration_requested:
                emit('sample', sample=asdict(GazeSample(captured, blink=blink)))
                if features is None or blink:
                    face_ready_since = None
                elif face_ready_since is None:
                    face_ready_since = now
                elif now - face_ready_since >= 0.4:
                    calibration_requested = False
                    camera_status_enabled = False
                    calibration = CalibrationSession(
                        width,
                        height,
                        # Validation sees gaze as Sonar does: through the configured smoothing.
                        smoother=PointSmoother(
                            smoother.min_cutoff, smoother.beta, width, height, asymmetric=False
                        ),
                    )
                    if reused:
                        calibration.index = TRAINING
                    emit('calibration', progress=asdict(calibration.progress()))
                continue
            prediction = tracker.predict(features) if features is not None and not blink else None
            if calibration is not None:
                session = calibration
                event = session.collect(features, prediction, now, blink)
                emit('sample', sample=asdict(GazeSample(captured, blink=blink)))
                if event == 'fit':
                    tracker.fit(session.features, session.labels)
                elif event == 'timeout':
                    tracker.model = None
                    reason = (
                        'your head stayed away from where calibration started'
                        if session.hint
                        else 'no usable frames arrived'
                    )
                    emit(
                        'error',
                        message=(
                            f'Calibration paused: marker timed out because {reason}. '
                            'Retry when comfortable.'
                        ),
                    )
                elif event == 'validate':
                    write_report(session, tracker)
                    try:
                        quality = tracker.validate(session.errors)
                    except ValueError as exc:
                        session.failed = True
                        if reused:
                            # The saved model no longer fits this user or setup.
                            quarantine_profile(profile)
                            reused = False
                        advice = session.advice(health.get('brightness'))
                        emit('error', message=f'{exc}. {advice} Then calibrate again.')
                    else:
                        save_problem = ''
                        if not reused:
                            try:
                                tracker.save(profile, identity, quality)
                            except (OSError, ValueError) as exc:
                                save_problem = (
                                    'Calibration works for this session but could not be saved '
                                    f'({type(exc).__name__}); you will need to calibrate again '
                                    'next time'
                                )
                        calibration = None
                        emit('calibrated', quality=quality, uncertainty=tracker.uncertainty)
                        if save_problem:
                            emit('status', message=save_problem)
                if calibration and (event or now - last_status >= 0.2):
                    hint = health['message'] if features is None else None
                    emit('calibration', progress=asdict(calibration.progress(hint)))
                    last_status = now
                continue
            valid = False
            if prediction is not None and not blink:
                x, y = float(prediction[0]), float(prediction[1])
                valid = -0.2 * width <= x <= 1.2 * width and -0.2 * height <= y <= 1.2 * height
                if valid:
                    x, y = smoother.update(captured, (x, y))
            else:
                x = y = 0.0
                smoother.reset()
            emit(
                'sample',
                sample=asdict(
                    GazeSample(
                        captured,
                        x + geometry['x'],
                        y + geometry['y'],
                        valid,
                        blink,
                        tracker.uncertainty,
                    )
                ),
            )
            if now - last_status >= 1:
                emit('metrics', fps=camera.fps, frame_age_ms=(time.monotonic() - captured) * 1000)
                last_status = now
    except Exception as exc:
        emit('error', message=f'Tracking unavailable: {type(exc).__name__}: {exc}')
        return 1
    finally:
        if not camera.stop():
            emit('status', message='Camera did not stop promptly; it will close when it responds')
        if tracker is not None:
            with contextlib.suppress(Exception):
                tracker.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
