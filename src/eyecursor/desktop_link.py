# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Desktop helper process and bridge messages, validated and exposed as Qt signals."""

import logging
import math
import os
import queue
from collections.abc import Callable, Mapping
from pathlib import Path
from typing import Any, TypeGuard

from PySide6.QtCore import QObject, QProcess, QProcessEnvironment, Signal

from eyecursor import paths
from eyecursor.bridge import Bridge, MemoryBridge
from eyecursor.sonar import TargetCandidate

log = logging.getLogger(__name__)

HELPER_STARTED_ERROR = 'Native helper could not start'
HELPER_EXITED_ERROR = 'Native desktop helper unavailable. See diagnostics or run --doctor.'


def _number(value: object) -> TypeGuard[int | float]:
    """A real, finite number; integers too large for a float are rejected, not raised."""
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return False
    try:
        return math.isfinite(value)
    except OverflowError:
        return False


def valid_geometry(value: object) -> bool:
    """A display description the tracker can use: a name and a positive size."""
    return (
        isinstance(value, dict)
        and isinstance(value.get('name'), str)
        and _number(value.get('width'))
        and _number(value.get('height'))
        and value['width'] > 0
        and value['height'] > 0
    )


class DesktopLink(QObject):
    """Owns the local bridge and the native helper process.

    ``poll`` drains the bridge and emits one signal per well-formed message. Malformed messages
    are logged and dropped so one bad packet never blocks the rest of the queue.
    """

    command = Signal(str, str)
    targets = Signal(str, object, float, bool)
    targets_invalid = Signal()
    context = Signal(str, object)
    unavailable = Signal(str)
    action_result = Signal(bool, float)
    scroll_failed = Signal()
    helper_failed = Signal(str)
    diagnostics = Signal(str)

    def __init__(self, socket: Path, local: bool, parent: QObject | None = None) -> None:
        super().__init__(parent)
        self.error = ''
        self.closing = False
        self.bridge: Bridge | MemoryBridge = MemoryBridge()
        if not local:
            candidate = Bridge(socket)
            try:
                candidate.start()
            except (OSError, ValueError, RuntimeError) as exc:
                self.error = f'Local desktop connection unavailable: {exc}'
                candidate.close()
            else:
                self.bridge = candidate
        self.helper = QProcess(self)
        self.helper.finished.connect(self.handle_finished)
        self.helper.errorOccurred.connect(self.handle_error)
        self.handlers: dict[str, Callable[[Mapping[str, Any]], None]] = {
            'command': self._command,
            'targets': self._targets,
            'context': self._context,
            'disconnected': self._unavailable,
            'unavailable': self._unavailable,
            'result': self._result,
            'scroll_result': self._scroll_result,
        }
        self.helper.readyReadStandardError.connect(self.read_errors)

    @property
    def connected(self) -> bool:
        return bool(self.bridge.connected)

    def send(self, message: Mapping[str, Any]) -> bool:
        return bool(self.bridge.send(dict(message)))

    def start_helper(self, socket: Path) -> None:
        """Launch the GTK helper under the system Python, which has the native bindings."""
        environment = QProcessEnvironment.systemEnvironment()
        environment.insert('PYTHONPATH', str(paths.package_parent()))
        self.helper.setProcessEnvironment(environment)
        self.helper.start(
            paths.system_python(),
            [
                '-m',
                'eyecursor.desktop_helper',
                '--socket',
                str(socket),
                '--owner-pid',
                str(os.getpid()),
            ],
        )

    def poll(self) -> None:
        """Dispatch every queued bridge message in order."""
        while True:
            try:
                message = self.bridge.incoming.get_nowait()
            except queue.Empty:
                return
            self.dispatch(message)

    def dispatch(self, message: object) -> None:
        if not isinstance(message, dict):
            log.warning('Dropped non-object desktop message')
            return
        kind = message.get('kind')
        handler = self.handlers.get(kind) if isinstance(kind, str) else None
        if handler is None:
            return
        try:
            handler(message)
        except (ValueError, OverflowError) as exc:
            log.warning('Dropped malformed %s message: %s', kind, exc)

    def _command(self, message: Mapping[str, Any]) -> None:
        name, reason = message.get('name'), message.get('reason', 'Cancelled')
        if not isinstance(name, str) or not isinstance(reason, str):
            raise ValueError('command needs text name and reason')
        self.command.emit(name, reason)

    def _targets(self, message: Mapping[str, Any]) -> None:
        window, stamp = message.get('window') or '', message.get('timestamp')
        available, values = message.get('available'), message.get('targets')
        try:
            if (
                not isinstance(window, str)
                or not _number(stamp)
                or not isinstance(available, bool)
                or not isinstance(values, list)
            ):
                raise ValueError('targets message has the wrong shape')
            targets = [TargetCandidate.from_dict(value) for value in values]
        except (KeyError, ValueError, TypeError, OverflowError) as exc:
            log.warning('Invalid target information: %s', exc)
            self.targets_invalid.emit()
            return
        self.targets.emit(window, targets, float(stamp), available)

    def _context(self, message: Mapping[str, Any]) -> None:
        window, geometry = message.get('window') or '', message.get('geometry')
        if not isinstance(window, str) or not valid_geometry(geometry):
            raise ValueError('context needs a window and display geometry')
        self.context.emit(window, geometry)

    def _unavailable(self, message: Mapping[str, Any]) -> None:
        reason = message.get('reason', 'Desktop helper disconnected')
        self.unavailable.emit(reason if isinstance(reason, str) else 'Desktop helper disconnected')

    def _result(self, message: Mapping[str, Any]) -> None:
        success, latency = message.get('success'), message.get('latency_ms')
        if not isinstance(success, bool) or not _number(latency):
            raise ValueError('result needs success and latency_ms')
        self.action_result.emit(success, float(latency))

    def _scroll_result(self, message: Mapping[str, Any]) -> None:
        success = message.get('success')
        if not isinstance(success, bool):
            raise ValueError('scroll_result needs success')
        if not success:
            self.scroll_failed.emit()

    def read_errors(self) -> None:
        text = bytes(self.helper.readAllStandardError().data()).decode(errors='replace').strip()
        if text:
            self.diagnostics.emit(text[-1000:])

    def handle_error(self, *_: object) -> None:
        if not self.closing:
            self.helper_failed.emit(HELPER_STARTED_ERROR)

    def handle_finished(self, *_: object) -> None:
        if not self.closing:
            self.helper_failed.emit(HELPER_EXITED_ERROR)

    def close(self) -> None:
        """Close the bridge and stop the helper, escalating terminate to kill."""
        self.closing = True
        self.bridge.close()
        if self.helper.state() == QProcess.ProcessState.NotRunning:
            return
        if not self.helper.waitForFinished(700):
            self.helper.terminate()
            if not self.helper.waitForFinished(500):
                self.helper.kill()
                self.helper.waitForFinished(500)
