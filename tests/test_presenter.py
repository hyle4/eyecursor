# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import os

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['QT_QPA_PLATFORMTHEME'] = ''
os.environ['QT_STYLE_OVERRIDE'] = 'Fusion'
import unittest
from unittest.mock import Mock, patch

try:
    from PySide6.QtCore import Qt
    from PySide6.QtWidgets import QApplication

    from eyecursor.commands import HELD_KEYS, qt_key_for
    from eyecursor.presenter import (
        DiagnosticsModel,
        Presenter,
        StatusModel,
        diagnostics_text,
        startup_status,
        status_text,
        tooltip_text,
    )
    from eyecursor.ui_overlay import SettingsOverlay
except ImportError:
    QApplication = None


def model(**changes):
    values = {
        'demo': False,
        'calibrated': True,
        'connected': True,
        'camera_problem': False,
        'sample_fresh': True,
        'actions_enabled': False,
        'message': 'Finding nearby controls',
    }
    return StatusModel(**{**values, **changes})


@unittest.skipIf(QApplication is None, 'Qt packages unavailable')
class PresenterTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def test_status_text_priorities(self):
        self.assertEqual(status_text(model()), 'Preview only · Finding nearby controls')
        self.assertEqual(
            status_text(model(actions_enabled=True)),
            'Confirmed actions enabled · Finding nearby controls',
        )
        self.assertEqual(status_text(model(notice='Moved')), 'Moved')
        self.assertIn('Waiting for fresh tracking', status_text(model(sample_fresh=False)))
        # Camera problems and missing calibration leave the line to whoever set it.
        self.assertIsNone(status_text(model(camera_problem=True)))
        self.assertIsNone(status_text(model(calibrated=False)))
        self.assertIsNone(status_text(model(connected=False)))
        self.assertIn('playground', status_text(model(demo=True)))
        noted = status_text(model(demo=True, startup_note='Settings broken'))
        self.assertTrue(noted.startswith('Settings broken · '))

    def test_startup_status_and_tooltip_and_diagnostics(self):
        self.assertIn('Start Sonar', startup_status('', ''))
        self.assertEqual(startup_status('warn', 'no bridge'), 'warn · no bridge')
        self.assertTrue(startup_status('warn', '').startswith('warn · Ready'))
        self.assertEqual(tooltip_text('F9'), 'Eyecursor Sonar · hold F9 to select')
        self.assertEqual(tooltip_text('F9', 'Moved'), 'Moved')
        text = diagnostics_text(DiagnosticsModel(30, 12.4, 41.7, 3, 2))
        self.assertIn('30.0 fps', text)
        self.assertIn('42 px', text)

    def test_presenter_writes_only_changes(self):
        settings = SettingsOverlay({})
        tray = Mock()
        tray.toolTip.return_value = ''
        presenter = Presenter(settings, tray)
        with (
            patch.object(settings.status, 'setText', wraps=settings.status.setText) as text,
            patch.object(
                settings.status,
                'setAccessibleDescription',
                wraps=settings.status.setAccessibleDescription,
            ) as described,
        ):
            for _ in range(5):
                presenter.set_status('Same')
            self.assertEqual((text.call_count, described.call_count), (1, 1))
            presenter.set_status('Different')
            self.assertEqual((text.call_count, described.call_count), (2, 2))
        presenter.set_trigger('F9')
        self.assertIn('F9', settings.instructions.text())
        tray.setToolTip.assert_called_with('Eyecursor Sonar · hold F9 to select')

    def test_key_mapping(self):
        self.assertEqual(qt_key_for('F8'), Qt.Key.Key_F8.value)
        self.assertEqual(qt_key_for('Scroll_Lock'), Qt.Key.Key_ScrollLock.value)
        self.assertEqual(qt_key_for('space'), Qt.Key.Key_Space.value)
        self.assertIsNone(qt_key_for('NotAKey'))
        self.assertEqual(HELD_KEYS[Qt.Key.Key_Escape], 'cancel')


if __name__ == '__main__':
    unittest.main()
