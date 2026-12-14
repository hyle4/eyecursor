# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Reusable, pauseable calibration with progress and an independent quality gate."""

from collections.abc import Mapping
from typing import Any

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import (
    QCloseEvent,
    QColor,
    QGuiApplication,
    QKeyEvent,
    QPainter,
    QPaintEvent,
    QPen,
    QScreen,
)
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget


class CalibrationUI(QWidget):
    """Full-screen calibration marker with pause, retry and exit."""

    pause_requested = Signal(bool)
    retry_requested = Signal()
    cancel_requested = Signal()

    def __init__(self) -> None:
        super().__init__()
        screen = QGuiApplication.primaryScreen()
        self.screen_w, self.screen_h = screen.size().width(), screen.size().height()
        self.setWindowTitle('Eyecursor · Calibration')
        self.is_active = False
        self.dot_x, self.dot_y = self.screen_w / 2, self.screen_h / 2
        self.paused = False
        self.error = ''
        layout = QVBoxLayout(self)
        layout.setContentsMargins(32, 24, 32, 24)
        self.title = QLabel('Find a comfortable position')
        self.title.setWordWrap(True)
        self.title.setStyleSheet('font-size: 22px; color: #eef3f5;')
        layout.addWidget(self.title)
        self.message = QLabel(
            'Look toward each marker. Blink normally. Space pauses; Escape exits.'
        )
        self.message.setWordWrap(True)
        self.message.setStyleSheet('font-size: 16px; color: #b6c3cc;')
        layout.addWidget(self.message)
        layout.addStretch()
        row = QHBoxLayout()
        self.progress = QLabel('Preparing camera')
        self.progress.setStyleSheet('color: #eef3f5; font-size: 16px;')
        row.addWidget(self.progress, 1)
        self.pause_button = QPushButton('Pause')
        self.pause_button.clicked.connect(self.toggle_pause)
        row.addWidget(self.pause_button)
        retry = QPushButton('Retry')
        retry.clicked.connect(self.retry_requested.emit)
        row.addWidget(retry)
        cancel = QPushButton('Exit calibration')
        cancel.clicked.connect(self.cancel_requested.emit)
        row.addWidget(cancel)
        layout.addLayout(row)
        self.setStyleSheet('CalibrationUI { background: #141c22; } QPushButton { padding: 12px; }')

    def begin(self, screen: QScreen | None = None) -> None:
        self.is_active, self.paused, self.error = True, False, ''
        self.pause_button.setText('Pause')
        if screen:
            self.setScreen(screen)
            self.setGeometry(screen.geometry())
            self.screen_w, self.screen_h = screen.size().width(), screen.size().height()
        self.showFullScreen()
        self.update()

    def update_progress(self, progress: Mapping[str, Any]) -> None:
        if not self.is_active:
            self.begin()
        self.dot_x, self.dot_y = progress['point']
        self.title.setText(progress['phase'])
        if not self.error:
            self.message.setText(progress['message'])
        self.progress.setText(
            f'{progress["completed"]} / {progress["total"]} markers · {progress["samples"]} samples'
        )
        self.update()

    def set_error(self, message: str) -> None:
        self.error = message
        self.message.setText(message + ' · Retry or exit when ready.')
        self.update()

    def update_dot(self, x: float, y: float) -> None:
        if self.is_active:
            self.dot_x, self.dot_y = x, y
            self.update()

    def toggle_pause(self) -> None:
        self.paused = not self.paused
        self.pause_button.setText('Resume' if self.paused else 'Pause')
        self.pause_requested.emit(self.paused)

    def keyPressEvent(self, event: QKeyEvent) -> None:
        if event.key() == Qt.Key.Key_Space and not event.isAutoRepeat():
            self.toggle_pause()
        elif event.key() == Qt.Key.Key_Escape:
            self.cancel_requested.emit()
        else:
            super().keyPressEvent(event)

    def paintEvent(self, event: QPaintEvent) -> None:
        if not self.is_active:
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        painter.setPen(QPen(QColor('#b6d7eb'), 2))
        painter.setBrush(QColor('#263f50'))
        painter.drawEllipse(int(self.dot_x) - 18, int(self.dot_y) - 18, 36, 36)
        painter.setBrush(QColor('#eef3f5'))
        painter.setPen(Qt.PenStyle.NoPen)
        painter.drawEllipse(int(self.dot_x) - 3, int(self.dot_y) - 3, 6, 6)

    def close_ui(self) -> None:
        self.is_active = False
        self.hide()

    def closeEvent(self, event: QCloseEvent) -> None:
        self.cancel_requested.emit()
        self.close_ui()
        event.ignore()
