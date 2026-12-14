# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import unittest

try:
    from PySide6.QtCore import QEvent, Qt
    from PySide6.QtGui import QCloseEvent, QGuiApplication, QKeyEvent
    from PySide6.QtWidgets import QApplication

    from eyecursor.ui_calibration import CalibrationUI
except ImportError:
    QApplication = None

PROGRESS = {
    'point': (120.5, 240.0),
    'phase': 'Look at the marker',
    'message': 'Hold your gaze steady',
    'completed': 3,
    'total': 14,
    'samples': 42,
}


@unittest.skipIf(QApplication is None, 'Qt packages unavailable')
class CalibrationUITests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.ui = CalibrationUI()
        self.addCleanup(self.ui.close_ui)
        self.events = []
        self.ui.pause_requested.connect(lambda value: self.events.append(('pause', value)))
        self.ui.retry_requested.connect(lambda: self.events.append(('retry',)))
        self.ui.cancel_requested.connect(lambda: self.events.append(('cancel',)))

    def key(self, key, repeated=False):
        return QKeyEvent(QEvent.Type.KeyPress, key, Qt.KeyboardModifier.NoModifier, '', repeated)

    def test_starts_inactive_with_the_dot_at_the_screen_centre(self):
        screen = QGuiApplication.primaryScreen().size()
        self.assertFalse(self.ui.is_active)
        self.assertEqual((self.ui.dot_x, self.ui.dot_y), (screen.width() / 2, screen.height() / 2))
        self.assertFalse(self.ui.isVisible())

    def test_begin_without_a_screen_activates_and_resets_pause_and_error(self):
        self.ui.paused, self.ui.error = True, 'Camera lost'
        self.ui.pause_button.setText('Resume')
        self.ui.begin()
        self.assertTrue(self.ui.is_active)
        self.assertFalse(self.ui.paused)
        self.assertEqual(self.ui.error, '')
        self.assertEqual(self.ui.pause_button.text(), 'Pause')
        self.assertTrue(self.ui.isVisible())

    def test_begin_adopts_the_given_screen_geometry(self):
        screen = QGuiApplication.primaryScreen()
        self.ui.screen_w = self.ui.screen_h = 1
        self.ui.begin(screen)
        self.assertEqual(
            (self.ui.screen_w, self.ui.screen_h), (screen.size().width(), screen.size().height())
        )
        self.assertEqual(self.ui.geometry(), screen.geometry())

    def test_progress_while_inactive_begins_calibration_and_updates_the_labels(self):
        self.ui.update_progress(PROGRESS)
        self.assertTrue(self.ui.is_active)
        self.assertEqual((self.ui.dot_x, self.ui.dot_y), (120.5, 240.0))
        self.assertEqual(self.ui.title.text(), 'Look at the marker')
        self.assertEqual(self.ui.message.text(), 'Hold your gaze steady')
        self.assertEqual(self.ui.progress.text(), '3 / 14 markers · 42 samples')

    def test_an_error_message_survives_progress_until_the_next_begin(self):
        self.ui.begin()
        self.ui.set_error('Camera lost')
        self.assertEqual(self.ui.message.text(), 'Camera lost · Retry or exit when ready.')
        self.ui.update_progress(PROGRESS)
        self.assertEqual(self.ui.message.text(), 'Camera lost · Retry or exit when ready.')
        self.assertEqual(self.ui.title.text(), 'Look at the marker')
        self.ui.begin()
        self.ui.update_progress(PROGRESS)
        self.assertEqual(self.ui.message.text(), 'Hold your gaze steady')

    def test_dot_moves_only_while_active(self):
        self.ui.update_dot(5, 6)
        self.assertNotEqual((self.ui.dot_x, self.ui.dot_y), (5, 6))
        self.ui.begin()
        self.ui.update_dot(5, 6)
        self.assertEqual((self.ui.dot_x, self.ui.dot_y), (5, 6))

    def test_pause_button_toggles_and_reports_the_state(self):
        self.ui.begin()
        self.ui.pause_button.click()
        self.assertEqual(self.ui.pause_button.text(), 'Resume')
        self.ui.pause_button.click()
        self.assertEqual(self.ui.pause_button.text(), 'Pause')
        self.assertEqual(self.events, [('pause', True), ('pause', False)])

    def test_space_pauses_but_key_repeat_does_not(self):
        self.ui.keyPressEvent(self.key(Qt.Key.Key_Space))
        self.ui.keyPressEvent(self.key(Qt.Key.Key_Space, repeated=True))
        self.assertEqual(self.events, [('pause', True)])

    def test_escape_cancels_and_other_keys_do_nothing(self):
        self.ui.keyPressEvent(self.key(Qt.Key.Key_Escape))
        self.ui.keyPressEvent(self.key(Qt.Key.Key_A))
        self.assertEqual(self.events, [('cancel',)])

    def test_retry_and_exit_buttons_emit_their_signals(self):
        buttons = {b.text(): b for b in self.ui.findChildren(type(self.ui.pause_button))}
        buttons['Retry'].click()
        buttons['Exit calibration'].click()
        self.assertEqual(self.events, [('retry',), ('cancel',)])

    def test_closing_requests_cancel_but_keeps_the_window_object_alive(self):
        self.ui.begin()
        event = QCloseEvent()
        self.ui.closeEvent(event)
        self.assertFalse(event.isAccepted())
        self.assertFalse(self.ui.is_active)
        self.assertFalse(self.ui.isVisible())
        self.assertEqual(self.events, [('cancel',)])

    def test_painting_while_inactive_draws_nothing_and_while_active_draws_the_marker(self):
        self.ui.resize(300, 200)
        idle = self.ui.grab().toImage()
        self.ui.begin()
        self.ui.update_dot(150, 100)
        self.ui.resize(300, 200)
        active = self.ui.grab().toImage()
        self.assertNotEqual(idle, active)
        centre = active.pixelColor(150, 100)
        self.assertEqual((centre.red(), centre.green(), centre.blue()), (0xEE, 0xF3, 0xF5))


if __name__ == '__main__':
    unittest.main()
