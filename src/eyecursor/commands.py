# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Command routing: gesture commands drive the engine, the rest are application actions."""

import functools
from collections.abc import Callable, Mapping
from typing import Any, Protocol

from PySide6.QtCore import Qt

from eyecursor.metrics import Metrics
from eyecursor.sonar import ActionDispatcher, SonarEngine

# Keys with a command while a gesture is held (the trigger itself is configurable).
HELD_KEYS: dict[int, str] = {
    Qt.Key.Key_Escape.value: 'cancel',
    Qt.Key.Key_Tab.value: 'next',
    Qt.Key.Key_Backtab.value: 'previous',
    Qt.Key.Key_Up.value: 'up',
    Qt.Key.Key_Down.value: 'down',
}
_KEYSYM_ALIASES = {
    'prior': 'pageup',
    'next': 'pagedown',
    'kp_enter': 'enter',
    'caps_lock': 'capslock',
    'scroll_lock': 'scrolllock',
    'num_lock': 'numlock',
}


@functools.cache
def _qt_keys() -> dict[str, int]:
    return {key.name.removeprefix('Key_').lower(): int(key.value) for key in Qt.Key}


def qt_key_for(keysym: str) -> int | None:
    """Map a configured trigger keysym (``F8``, ``Pause``, ``Scroll_Lock``) to a Qt key code.

    Returns ``None`` when Qt has no matching key; the compositor binding still works then.
    """
    table = _qt_keys()
    name = keysym.lower()
    name = _KEYSYM_ALIASES.get(name, name)
    return table.get(name, table.get(name.replace('_', '')))


class CommandHost(Protocol):
    """What the router needs from the controller."""

    engine: SonarEngine
    metrics: Metrics
    dispatcher: ActionDispatcher
    calibrated: bool

    def actions_ready(self) -> bool: ...
    def scroll_interval(self) -> float: ...
    def cancel(self, reason: str = ...) -> None: ...
    def send(self, message: Mapping[str, Any]) -> bool: ...
    def notify(self, text: str) -> None: ...
    def toggle_pause(self) -> None: ...
    def start_sonar(self) -> None: ...
    def check_camera(self) -> None: ...
    def show_settings(self) -> None: ...
    def recalibrate(self) -> None: ...
    def shutdown(self) -> None: ...


class CommandRouter:
    """Maps command names from the keyboard, tray and desktop helper to behaviour."""

    def __init__(self, host: CommandHost) -> None:
        self.host = host
        self.press_time: float | None = None
        self.was_ready = False
        self.last_scroll = 0.0
        self.last_selected: str | None = None
        self.actions: dict[str, Callable[[], None]] = {
            'pause': host.toggle_pause,
            'start': host.start_sonar,
            'camera': host.check_camera,
            'settings': host.show_settings,
            'calibrate': host.recalibrate,
            'quit': host.shutdown,
        }

    def handle(self, name: str, reason: str, now: float) -> bool:
        """Run one command; returns whether the caller should refresh the view afterwards."""
        host = self.host
        if name == 'begin':
            return self._begin(now)
        if name == 'end':
            self._end(now)
        elif name == 'cancel':
            host.cancel(reason)
        elif name in ('next', 'previous'):
            host.engine.cycle(1 if name == 'next' else -1, now)
            host.metrics.counts['candidate_cycles'] += 1
        elif name in ('up', 'down'):
            self._scroll(1 if name == 'down' else -1, now)
        elif name in self.actions:
            self.actions[name]()
        return True

    def _begin(self, now: float) -> bool:
        host = self.host
        if not host.calibrated or host.engine.paused:
            host.notify('Paused' if host.engine.paused else 'Calibrate before selecting')
            host.send({'kind': 'reset', 'cancel': True})
            return False
        session = host.engine.session
        was_held = bool(session and session.held)
        host.engine.press(now)
        session = host.engine.session
        if not was_held and session and session.held:
            host.metrics.counts['attempts'] += 1
            self.press_time, self.was_ready = now, False
            self.last_scroll = 0.0
        return True

    def _end(self, now: float) -> None:
        host = self.host
        intent = host.engine.release(now)
        if intent:
            host.dispatcher.enabled = host.actions_ready()
            host.metrics.counts['confirmed_intentions'] += 1
            if not host.dispatcher.dispatch(intent):
                host.metrics.counts['preview_only_releases'] += 1
        host.send({'kind': 'reset', 'cancel': False})

    def _scroll(self, direction: int, now: float) -> None:
        host = self.host
        if (
            host.engine.scroll(direction, now)
            and host.actions_ready()
            and now - self.last_scroll >= host.scroll_interval()
        ):
            self.last_scroll = now
            host.send(
                {
                    'kind': 'scroll',
                    'direction': direction,
                    'timestamp': now,
                    'window': host.engine.window,
                }
            )

    def observe_view(self, view: Mapping[str, Any], now: float) -> None:
        """Record gesture metrics (target switches, time to ready) from the latest view."""
        selected = view['selected']['identity'] if view['selected'] else None
        if selected and selected != self.last_selected and self.last_selected is not None:
            self.host.metrics.counts['target_switches'] += 1
        self.last_selected = selected
        if view['ready'] and not self.was_ready and self.press_time is not None:
            self.host.metrics.acquisition_latencies.append((now - self.press_time) * 1000)
            self.was_ready = True
