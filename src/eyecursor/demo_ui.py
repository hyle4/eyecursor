# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Local browsing playground. Selection here cannot act on another application."""

import hashlib
from collections.abc import Mapping
from dataclasses import asdict
from typing import Any

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QCloseEvent, QColor, QFontMetrics, QPainter, QPaintEvent, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from eyecursor import sonar_paint
from eyecursor.sonar import Rect, TargetCandidate


def _color(rgba: sonar_paint.RGBA) -> QColor:
    return QColor.fromRgbF(*rgba)


class DemoWindow(QWidget):
    """Playground window; emits ``closed`` when the user closes it."""

    closed = Signal()

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle('Eyecursor · Local sonar playground')
        self.resize(960, 680)
        self.activations = 0
        layout = QVBoxLayout(self)
        layout.setContentsMargins(48, 38, 48, 38)
        row = QHBoxLayout()
        brand = QLabel('SONAR / READING ROOM')
        brand.setStyleSheet('font-size: 13px; color: #526c7c;')
        row.addWidget(brand, 1)
        self.buttons: list[QPushButton] = []
        for caption in ('Article', 'References', 'Reading list'):
            button = QPushButton(caption)
            button.clicked.connect(self.activated)
            self.buttons.append(button)
            row.addWidget(button)
        layout.addLayout(row)
        title = QLabel('Let your eyes read.\nLet the system find the control.')
        title.setStyleSheet('font-size: 32px; font-weight: 600; color: #162e3d;')
        title.setWordWrap(True)
        layout.addSpacing(32)
        layout.addWidget(title)
        body = QLabel(
            'This local playground uses the mouse position to simulate approximate gaze. '
            'Hover near a button, hold Space, and release when its outline says it is ready.\n\n'
            'You can choose a neighboring target with Tab while holding Space. '
            'Escape cancels. Ordinary reading stays quiet. '
            'The real tracker uses the same selection engine with camera estimates.'
        )
        body.setWordWrap(True)
        body.setStyleSheet('font-size: 18px; color: #3b5362;')
        layout.addWidget(body)
        layout.addStretch()
        links = QHBoxLayout()
        for caption in ('Read the source', 'Save for later', 'Next article'):
            button = QPushButton(caption)
            button.clicked.connect(self.activated)
            self.buttons.append(button)
            links.addWidget(button)
        layout.addLayout(links)
        self.result = QLabel('Preview locally. Desktop input is untouched.')
        self.result.setStyleSheet('font-size: 14px; color: #526c7c;')
        layout.addWidget(self.result)
        self.setStyleSheet(
            'DemoWindow { background: #f3f5f6; } QPushButton { padding: 12px 18px; '
            'background: #e2eaf0; color: #19394e; border: 1px solid #879aa6; border-radius: 6px; }'
        )

    def activated(self) -> None:
        self.activations += 1
        self.result.setText(f'Activated once · {self.activations} deliberate selection(s)')

    def closeEvent(self, event: QCloseEvent) -> None:
        self.closed.emit()
        event.accept()

    def targets(self) -> list[TargetCandidate]:
        targets: list[TargetCandidate] = []
        for index, button in enumerate(self.buttons):
            point = button.mapToGlobal(QPoint(0, 0))
            bounds = Rect(point.x(), point.y(), button.width(), button.height())
            revision = hashlib.sha256(str(asdict(bounds)).encode()).hexdigest()[:16]
            targets.append(
                TargetCandidate(str(index), 'demo', revision, bounds, button.text(), 'button')
            )
        return targets


class DemoPreview(QWidget):
    """Transparent overlay that draws the same sonar outlines as the native helper."""

    def __init__(self, owner: DemoWindow) -> None:
        super().__init__(owner)
        self.owner = owner
        self.setAttribute(Qt.WidgetAttribute.WA_TranslucentBackground)
        self.setAttribute(Qt.WidgetAttribute.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.FocusPolicy.NoFocus)
        self.view: Mapping[str, Any] = {}
        self.high_contrast = False

    def set_view(self, view: Mapping[str, Any], high_contrast: bool = False) -> None:
        rect = self.owner.rect()
        if view == self.view and high_contrast == self.high_contrast and rect == self.geometry():
            return
        self.setGeometry(rect)
        self.view, self.high_contrast = view, high_contrast
        self.setVisible(sonar_paint.is_visible(view))
        self.raise_()
        self.update()

    def paintEvent(self, event: QPaintEvent) -> None:
        if not sonar_paint.is_visible(self.view):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.RenderHint.Antialiasing)
        origin = self.owner.mapToGlobal(QPoint(0, 0))
        origin_xy = (origin.x(), origin.y())
        painter.setBrush(Qt.BrushStyle.NoBrush)
        for outline in sonar_paint.outlines(self.view, origin_xy, self.high_contrast):
            for stroke in outline.strokes:
                painter.setPen(QPen(_color(stroke.color), stroke.width))
                painter.drawRoundedRect(
                    int(outline.x),
                    int(outline.y),
                    int(outline.width),
                    int(outline.height),
                    outline.radius,
                    outline.radius,
                )
        font = painter.font()
        font.setPixelSize(sonar_paint.FONT_PIXELS)
        painter.setFont(font)
        metrics = QFontMetrics(font)
        width, height = self.width(), self.height()
        x, y = sonar_paint.label_anchor(self.view, width, height, origin_xy)
        text = sonar_paint.elide(
            sonar_paint.label_text(self.view),
            sonar_paint.text_limit(width),
            lambda s: float(metrics.horizontalAdvance(s)),
        )
        x, y, box = sonar_paint.fit_label(x, y, metrics.horizontalAdvance(text), width, height)
        painter.setPen(Qt.PenStyle.NoPen)
        painter.setBrush(_color((*sonar_paint.COLORS['dark'], 0.98)))
        painter.drawRoundedRect(int(x), int(y), int(box), sonar_paint.LABEL_HEIGHT, 6, 6)
        painter.setPen(QColor.fromRgbF(*sonar_paint.COLORS['text']))
        painter.drawText(int(x) + sonar_paint.LABEL_PADDING, int(y) + 22, text)
