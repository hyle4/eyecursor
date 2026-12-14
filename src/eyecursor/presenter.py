# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""View-model to widget text. Text is built by pure functions and only pushed when it changes."""

from collections.abc import Callable
from dataclasses import dataclass

from PySide6.QtCore import QObject, Qt
from PySide6.QtGui import QColor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QLabel, QMenu, QSystemTrayIcon

from eyecursor.ui_overlay import SettingsOverlay

READY_TEXT = 'Ready · press Start Sonar to check your camera and calibrate'
PLAYGROUND_TEXT = 'Local playground · actions stay inside this window'
WAITING_TEXT = 'Waiting for fresh tracking · blink normally or check camera framing'


@dataclass(frozen=True)
class StatusModel:
    """Everything the status line depends on."""

    demo: bool
    calibrated: bool
    connected: bool
    camera_problem: bool
    sample_fresh: bool
    actions_enabled: bool
    message: str
    notice: str = ''
    startup_note: str = ''


@dataclass(frozen=True)
class DiagnosticsModel:
    """Measurements shown when diagnostics are enabled."""

    fps: float = 0
    frame_age_ms: float = 0
    p95_error_px: float = 0
    attempts: int = 0
    confirmed: int = 0


def startup_status(warning: str, bridge_error: str) -> str:
    """First status line: settings warning, then either the connection error or the hint."""
    return ' · '.join(part for part in (warning, bridge_error or READY_TEXT) if part)


def status_text(model: StatusModel) -> str | None:
    """The status line for a live view, or ``None`` when something else owns the line."""
    if model.demo:
        return (
            f'{model.startup_note} · {PLAYGROUND_TEXT}' if model.startup_note else PLAYGROUND_TEXT
        )
    if not (model.calibrated and model.connected and not model.camera_problem):
        return None
    if model.notice:
        return model.notice
    if not model.sample_fresh:
        return WAITING_TEXT
    mode = 'Confirmed actions enabled' if model.actions_enabled else 'Preview only'
    return f'{mode} · {model.message}'


def diagnostics_text(model: DiagnosticsModel) -> str:
    return (
        f'Capture: {model.fps:.1f} fps · frame age: {model.frame_age_ms:.0f} ms\n'
        f'Validation error (95%): {model.p95_error_px:.0f} px\n'
        f'Selection attempts: {model.attempts} · confirmed actions: {model.confirmed}'
    )


def tooltip_text(trigger: str, notice: str = '') -> str:
    return notice or f'Eyecursor Sonar · hold {trigger} to select'


def make_tray(
    parent: QObject,
    actions: list[tuple[str, Callable[[], None]]],
    on_activated: Callable[[], None],
    tooltip: str,
) -> QSystemTrayIcon:
    """Build the tray icon and menu; it is only shown when a system tray exists."""
    tray = QSystemTrayIcon(parent)
    pixmap = QPixmap(32, 32)
    pixmap.fill(Qt.GlobalColor.transparent)
    painter = QPainter(pixmap)
    painter.setRenderHint(QPainter.RenderHint.Antialiasing)
    painter.setPen(QColor('#88bedf'))
    painter.drawEllipse(4, 4, 24, 24)
    painter.drawEllipse(11, 11, 10, 10)
    painter.end()
    tray.setIcon(QIcon(pixmap))
    tray.setToolTip(tooltip)
    menu = QMenu()
    for title, callback in actions:
        menu.addAction(title, callback)
    tray.setContextMenu(menu)
    tray.activated.connect(lambda _: on_activated())
    if QSystemTrayIcon.isSystemTrayAvailable():
        tray.show()
    return tray


class Presenter:
    """Pushes text to the settings window and tray, skipping anything unchanged.

    Re-setting identical text still triggers relayouts and makes screen readers repeat it,
    so every write goes through a comparison with what the widget already shows.
    """

    def __init__(self, settings: SettingsOverlay, tray: QSystemTrayIcon) -> None:
        self.settings = settings
        self.tray = tray
        self.trigger = 'F8'
        self.notice = ''

    @staticmethod
    def _set_label(label: QLabel, text: str, describe: bool = False) -> None:
        if label.text() != text:
            label.setText(text)
        if describe and label.accessibleDescription() != text:
            label.setAccessibleDescription(text)

    def set_status(self, text: str) -> None:
        self._set_label(self.settings.status, text, describe=True)

    def set_diagnostics(self, text: str) -> None:
        self._set_label(self.settings.diagnostics, text)

    def set_start_label(self, text: str) -> None:
        if self.settings.start_button.text() != text:
            self.settings.start_button.setText(text)

    def set_paused(self, paused: bool) -> None:
        text = 'Resume' if paused else 'Pause'
        if self.settings.pause_button.text() != text:
            self.settings.pause_button.setText(text)

    def set_actions_available(self, available: bool) -> None:
        if self.settings.enable_actions.isEnabled() != available:
            self.settings.enable_actions.setEnabled(available)

    def set_trigger(self, label: str) -> None:
        self.trigger = label
        self.settings.set_trigger_key(label)
        self._set_tooltip()

    def _set_tooltip(self) -> None:
        text = tooltip_text(self.trigger, self.notice)
        if self.tray.toolTip() != text:
            self.tray.setToolTip(text)

    def render(self, status: StatusModel, diagnostics: DiagnosticsModel) -> None:
        """Refresh the status line, diagnostics and tray tooltip from the latest state."""
        self.notice = status.notice
        text = status_text(status)
        if text is not None:
            self.set_status(text)
        self.set_diagnostics(diagnostics_text(diagnostics))
        self._set_tooltip()
