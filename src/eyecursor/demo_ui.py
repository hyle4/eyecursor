"""Local browsing playground. Selection here cannot act on another application."""

import hashlib
from dataclasses import asdict

from PySide6.QtCore import QPoint, Qt
from PySide6.QtGui import QColor, QPainter, QPen
from PySide6.QtWidgets import QHBoxLayout, QLabel, QPushButton, QVBoxLayout, QWidget

from eyecursor.sonar import Rect, TargetCandidate


class DemoWindow(QWidget):
    def __init__(self):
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
        self.buttons = []
        for text in ('Article', 'References', 'Reading list'):
            button = QPushButton(text)
            button.clicked.connect(self.activated)
            self.buttons.append(button)
            row.addWidget(button)
        layout.addLayout(row)
        title = QLabel('Let your eyes read.\nLet the system find the control.')
        title.setStyleSheet('font-size: 32px; font-weight: 600; color: #162e3d;')
        title.setWordWrap(True)
        layout.addSpacing(32)
        layout.addWidget(title)
        text = QLabel(
            'This local playground uses the mouse position to simulate approximate gaze. '
            'Hover near a button, hold Space, and release when its outline says it is ready.\n\n'
            'You can choose a neighboring target with Tab while holding Space. '
            'Escape cancels. Ordinary reading stays quiet. '
            'The real tracker uses the same selection engine with camera estimates.'
        )
        text.setWordWrap(True)
        text.setStyleSheet('font-size: 18px; color: #3b5362;')
        layout.addWidget(text)
        layout.addStretch()
        links = QHBoxLayout()
        for text in ('Read the source', 'Save for later', 'Next article'):
            button = QPushButton(text)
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

    def activated(self):
        self.activations += 1
        self.result.setText(f'Activated once · {self.activations} deliberate selection(s)')

    def closeEvent(self, event):
        if hasattr(self, 'on_close'):
            self.on_close()
        event.accept()

    def targets(self):
        targets = []
        for index, button in enumerate(self.buttons):
            point = button.mapToGlobal(QPoint(0, 0))
            bounds = Rect(point.x(), point.y(), button.width(), button.height())
            revision = hashlib.sha256(str(asdict(bounds)).encode()).hexdigest()[:16]
            targets.append(
                TargetCandidate(str(index), 'demo', revision, bounds, button.text(), 'button')
            )
        return targets


class DemoPreview(QWidget):
    def __init__(self, owner):
        super().__init__(owner)
        self.owner = owner
        self.setAttribute(Qt.WA_TranslucentBackground)
        self.setAttribute(Qt.WA_TransparentForMouseEvents)
        self.setFocusPolicy(Qt.NoFocus)
        self.view = {}

    def set_view(self, view):
        self.setGeometry(self.owner.rect())
        self.view = view
        self.setVisible(view['active'] or view.get('notice', False))
        self.raise_()
        self.update()

    def paintEvent(self, event):
        if not self.view.get('active') and not self.view.get('notice'):
            return
        painter = QPainter(self)
        painter.setRenderHint(QPainter.Antialiasing)
        origin = self.owner.mapToGlobal(QPoint(0, 0))
        selected = self.view.get('selected')
        for target in self.view.get('alternatives', []) + ([selected] if selected else []):
            bounds = target['bounds']
            x, y = bounds['x'] - origin.x() - 4, bounds['y'] - origin.y() - 4
            painter.setBrush(Qt.NoBrush)
            painter.setPen(
                QPen(
                    QColor('#15202b' if target == selected else '#71818b'),
                    5 if target == selected else 1,
                )
            )
            painter.drawRoundedRect(
                int(x), int(y), int(bounds['width'] + 8), int(bounds['height'] + 8), 6, 6
            )
            painter.setPen(
                QPen(
                    QColor('#88bedf' if target == selected else '#71818b'),
                    3 if target == selected else 1,
                )
            )
            painter.drawRoundedRect(
                int(x), int(y), int(bounds['width'] + 8), int(bounds['height'] + 8), 6, 6
            )
        font = painter.font()
        font.setPixelSize(14)
        painter.setFont(font)
        if selected:
            bounds = selected['bounds']
            x = max(8, min(int(bounds['x'] - origin.x()), self.width() - 350))
            y = min(int(bounds['y'] - origin.y() + bounds['height'] + 12), self.height() - 46)
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor('#141c22'))
            painter.drawRoundedRect(x, y, 342, 34, 6, 6)
            painter.setPen(QColor('#eef3f5'))
            prefix = (
                ('Preview only: ' if self.view.get('preview_only') else 'Release: ')
                if self.view.get('ready')
                else 'Settling: '
            )
            text = prefix + selected['label']
            painter.drawText(x + 12, y + 22, text)

        else:
            painter.setPen(Qt.NoPen)
            painter.setBrush(QColor('#141c22'))
            painter.drawRoundedRect(20, self.height() - 58, 360, 34, 6, 6)
            painter.setPen(QColor('#eef3f5'))
            painter.drawText(
                32, self.height() - 36, self.view.get('message', 'Finding nearby controls')
            )
