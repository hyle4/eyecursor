# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Small, resizable settings window; ordinary reading has no persistent sidebar."""

from typing import Any, Protocol

from PySide6.QtCore import Qt, Signal
from PySide6.QtGui import QCloseEvent
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFormLayout,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QScrollArea,
    QSlider,
    QSpinBox,
    QVBoxLayout,
    QWidget,
)


class SettingsSource(Protocol):
    """Read access to settings; ``ConfigManager`` and plain dicts both satisfy it."""

    def get(self, key: str, default: Any = None, /) -> Any: ...


class SettingsOverlay(QWidget):
    """Settings window with the status line, start/pause controls and comfort sliders."""

    start_requested = Signal()
    camera_check_requested = Signal()
    setting_changed = Signal(str, object)
    pause_requested = Signal()
    recalibrate_requested = Signal()
    close_requested = Signal()

    def __init__(self, config: SettingsSource | None = None) -> None:
        super().__init__()
        self.config: SettingsSource = {} if config is None else config
        self.setWindowTitle('Eyecursor · Comfort and controls')
        self.setMinimumSize(410, 360)
        self.resize(460, 610)
        outer = QVBoxLayout(self)
        outer.setContentsMargins(24, 24, 24, 24)
        self.heading = QLabel('Eyecursor Sonar')
        self.heading.setObjectName('heading')
        outer.addWidget(self.heading)
        self.status = QLabel('Preview only · waiting for desktop connection')
        self.status.setWordWrap(True)
        self.status.setAccessibleName('Selection status')
        outer.addWidget(self.status)
        self.instructions = QLabel()
        self.instructions.setWordWrap(True)
        self.set_trigger_key(str(self.config.get('trigger_key', 'F8')))
        outer.addWidget(self.instructions)
        self.start_button = QPushButton('Start Sonar')
        self.start_button.setObjectName('startSonar')
        self.start_button.setToolTip(
            'Check the camera, calibrate, then enable deliberate held selections'
        )
        self.start_button.clicked.connect(self.start_requested.emit)
        outer.addWidget(self.start_button)
        check_camera = QPushButton('Check camera')
        check_camera.clicked.connect(self.camera_check_requested.emit)
        outer.addWidget(check_camera)
        privacy = QLabel('Camera checks use text only. Your face is never displayed or recorded.')
        privacy.setWordWrap(True)
        outer.addWidget(privacy)
        self.enable_actions = QCheckBox('Enable confirmed actions')
        self.enable_actions.setChecked(self.config.get('actuation_enabled', False))
        self.enable_actions.setEnabled(False)
        self.enable_actions.setToolTip(
            'Available after calibration and browser targeting are verified in this session'
        )
        self.enable_actions.toggled.connect(
            lambda value: self.setting_changed.emit('actuation_enabled', value)
        )
        outer.addWidget(self.enable_actions)
        actions = QHBoxLayout()
        self.pause_button = QPushButton('Pause')
        self.pause_button.clicked.connect(self.pause_requested.emit)
        actions.addWidget(self.pause_button)
        calibrate = QPushButton('Calibrate')
        calibrate.clicked.connect(self.recalibrate_requested.emit)
        actions.addWidget(calibrate)
        outer.addLayout(actions)
        scroll = QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QFrame.Shape.NoFrame)
        content = QWidget()
        form = QFormLayout(content)
        form.setRowWrapPolicy(QFormLayout.RowWrapPolicy.WrapAllRows)
        form.setVerticalSpacing(12)
        self.sliders: dict[str, QSlider] = {}
        for key, title, low, high, suffix in (
            ('acquisition_ms', 'Selection settling time', 80, 600, ' ms'),
            ('acquisition_radius', 'Minimum target reach', 48, 160, ' px'),
            ('hysteresis_ms', 'Neighbor switching stability', 60, 400, ' ms'),
            ('smoothing_min_cutoff', 'Gaze response', 1, 120, ''),
        ):
            label = QLabel()
            slider = QSlider(Qt.Orientation.Horizontal)
            slider.setRange(low, high)
            slider.setMinimumHeight(32)
            scale = 10 if key == 'smoothing_min_cutoff' else 1
            slider.setValue(round(self.config.get(key, 4 if scale == 10 else low) * scale))
            slider.setAccessibleName(title)

            def changed(
                value: int,
                k: str = key,
                text: str = title,
                unit: str = suffix,
                widget: QLabel = label,
                factor: int = scale,
            ) -> None:
                amount = value / factor if factor != 1 else value
                widget.setText(f'{text}: {amount:g}{unit}')
                self.setting_changed.emit(k, amount)

            label.setText(f'{title}: {slider.value() / scale:g}{suffix}')
            slider.valueChanged.connect(changed)
            self.sliders[key] = slider
            if key == 'acquisition_radius':
                slider.setToolTip(
                    'Measured tracking error may widen the reach to reduce precise eye movements'
                )
            form.addRow(label, slider)
        self.theme = QComboBox()
        self.theme.addItems(['System', 'Light', 'Dark'])
        self.theme.setCurrentText(self.config.get('theme', 'system').title())
        self.theme.setAccessibleName('Appearance')
        self.theme.currentTextChanged.connect(
            lambda value: self.setting_changed.emit('theme', value.lower())
        )
        form.addRow('Appearance', self.theme)
        camera = QSpinBox()
        camera.setRange(0, 16)
        camera.setValue(self.config.get('camera_index', 0))
        camera.setAccessibleName('Camera device index')
        camera.valueChanged.connect(lambda value: self.setting_changed.emit('camera_index', value))
        form.addRow('Camera device', camera)
        for key, title in [
            ('reduced_motion', 'Reduce visual transitions'),
            ('high_contrast', 'Stronger target outlines'),
        ]:
            checkbox = QCheckBox(title)
            checkbox.setChecked(self.config.get(key, key == 'reduced_motion'))
            checkbox.toggled.connect(lambda value, k=key: self.setting_changed.emit(k, value))
            form.addRow(checkbox)
        self.show_diagnostics = QCheckBox('Show tracking diagnostics')
        self.show_diagnostics.setChecked(self.config.get('show_diagnostics', False))
        form.addRow(self.show_diagnostics)
        self.diagnostics = QLabel('No tracking measurements yet')
        self.diagnostics.setWordWrap(True)
        self.diagnostics.setVisible(self.show_diagnostics.isChecked())
        self.show_diagnostics.toggled.connect(self.diagnostics.setVisible)
        self.show_diagnostics.toggled.connect(
            lambda value: self.setting_changed.emit('show_diagnostics', value)
        )
        form.addRow(self.diagnostics)
        scroll.setWidget(content)
        outer.addWidget(scroll, 1)
        close = QPushButton('Quit Eyecursor')
        close.clicked.connect(self.close_requested.emit)
        outer.addWidget(close)
        self.apply_theme()

    def set_trigger_key(self, name: str) -> None:
        """Rebuild the instruction text for the configured trigger key."""
        self.instructions.setText(
            f'Look near a control. Hold {name} to preview. Release to activate.\n'
            'While held: Tab chooses neighbors, ↑ / ↓ scroll, Escape cancels.'
        )

    def apply_theme(self) -> None:
        theme = self.config.get('theme', 'system')
        dark = theme == 'dark' or (
            theme == 'system' and self.palette().window().color().lightness() < 128
        )
        background, text, muted, surface = (
            ('#141c22', '#eef3f5', '#b6c3cc', '#24323c')
            if dark
            else ('#f3f5f6', '#182630', '#475c6b', '#dbe4e9')
        )
        accent = '#88bedf' if dark else '#215f85'
        self.setStyleSheet(f"""
            SettingsOverlay {{ background: {background}; color: {text}; }}
            QLabel {{ color: {text}; font-size: 14px; }}
            QLabel#heading {{ font-size: 23px; font-weight: 600; }}
            QScrollArea, QScrollArea > QWidget > QWidget {{ background: {background}; }}
            QPushButton {{ background: {surface}; color: {text}; padding: 11px 14px;
                          border: 1px solid {muted}; border-radius: 6px; min-height: 20px; }}
            QPushButton:focus, QComboBox:focus {{ border: 2px solid {accent}; }}
            QPushButton#startSonar {{ background: {accent}; color: {background};
                                     font-weight: 600; }}
            QSlider:focus, QCheckBox:focus, QSpinBox:focus {{
                border: 2px solid {accent}; border-radius: 4px; }}
            QCheckBox {{ color: {text}; spacing: 8px; font-size: 14px; min-height: 28px; }}
            QComboBox {{ padding: 8px; background: {surface}; color: {text}; }}
            QSlider::groove:horizontal {{ height: 5px; background: {surface};
                                         border-radius: 2px; }}
            QSlider::handle:horizontal {{ background: {accent}; width: 20px; margin: -8px 0;
                                         border-radius: 5px; }}
        """)

    def closeEvent(self, event: QCloseEvent) -> None:
        self.hide()
        event.ignore()
