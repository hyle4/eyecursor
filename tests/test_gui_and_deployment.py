import os

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['QT_QPA_PLATFORMTHEME'] = ''
os.environ['QT_STYLE_OVERRIDE'] = 'Fusion'
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

sys.path.insert(0, str(Path(__file__).resolve().parent.parent / 'scripts'))
from integrate_desktop import render_bindings, validate_conflicts

try:
    from PySide6.QtCore import QEvent, QPoint, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication

    from eyecursor.main import Controller
except ImportError:
    QApplication = None


class DeploymentTests(unittest.TestCase):
    def test_installer_never_overwrites_a_conflicting_binding(self):
        for mask in (0, 65, 68):
            with self.assertRaises(ValueError):
                validate_conflicts(
                    [
                        {
                            'key': 'F8',
                            'modmask': mask,
                            'submap': '',
                            'description': 'Existing action',
                        }
                    ],
                    'F8',
                )

    def test_existing_own_bindings_are_idempotent(self):
        validate_conflicts(
            [{'key': 'F8', 'modmask': 0, 'submap': '', 'description': 'Sonar: preview'}], 'F8'
        )

    def test_invalid_trigger_is_rejected(self):
        with self.assertRaises(ValueError):
            render_bindings(key='F8"; injected()')

    def test_shell_and_lua_quotes_are_separate(self):
        text = render_bindings(Path('/tmp/Project with spaces'), 'F7')
        self.assertIn("'/tmp/Project with spaces/.venv/bin/eyecursor-ctl'", text)
        self.assertIn('release = true, ignore_mods = true', text)
        self.assertIn('hl.get_current_submap() == "eyecursor-preview"', text)


@unittest.skipIf(QApplication is None, 'Qt packages unavailable')
class GuiIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        args = SimpleNamespace(
            config=Path(self.directory.name) / 'settings.json',
            demo=True,
            headless=True,
            smoke=False,
            baseline=False,
            enable_actions=False,
            benchmark_output=None,
            socket=Path(self.directory.name) / 'control.sock',
        )
        self.controller = Controller(self.app, args)
        self.controller.timer.stop()
        self.app.processEvents()
        bounds = self.controller.demo.targets()[0].bounds
        self.controller.demo_point = QPoint(
            int(bounds.x + bounds.width / 2), int(bounds.y + bounds.height / 2)
        )
        self.controller.engine.acquisition = 0
        self.controller.tick()

    def tearDown(self):
        self.controller.shutdown()
        self.controller.demo.hide()
        self.controller.settings.hide()
        self.directory.cleanup()

    def key(self, kind, key, repeated=False):
        return QKeyEvent(kind, key, Qt.NoModifier, '', repeated)

    def test_keyboard_press_release_activates_once_and_clears_preview(self):
        core = self.controller
        core.eventFilter(core.demo, self.key(QEvent.KeyPress, Qt.Key_F8))
        self.assertTrue(core.engine.view()['ready'])
        for _ in range(3):
            core.eventFilter(core.demo, self.key(QEvent.KeyPress, Qt.Key_F8, True))
        core.eventFilter(core.demo, self.key(QEvent.KeyRelease, Qt.Key_F8))
        core.eventFilter(core.demo, self.key(QEvent.KeyRelease, Qt.Key_F8))
        self.assertEqual(core.demo.activations, 1)
        self.assertFalse(core.engine.view()['active'])

    def test_escape_cancels_without_activating_a_local_control(self):
        core = self.controller
        core.eventFilter(core.demo, self.key(QEvent.KeyPress, Qt.Key_F8))
        core.eventFilter(core.demo, self.key(QEvent.KeyPress, Qt.Key_Escape))
        core.eventFilter(core.demo, self.key(QEvent.KeyRelease, Qt.Key_F8))
        self.assertEqual(core.demo.activations, 0)

    def test_disabling_actions_before_release_cannot_dispatch(self):
        core = self.controller
        core.handle_command('begin')
        demo = core.demo
        core.demo = None
        core.bridge.connected = True
        core.browser_verified = True
        core.calibrated = True
        core.config.set('actuation_enabled', False)
        core.dispatcher.enabled = True  # Simulate a previously enabled frame.
        core.handle_command('end')
        self.assertFalse(core.dispatcher.enabled)
        messages = list(core.bridge.outgoing.queue)
        self.assertFalse(any(message['kind'] == 'execute' for message in messages))
        core.demo = demo

    def test_calibration_reopens_and_pause_is_reversible(self):
        calibration = self.controller.calibration
        calibration.begin()
        calibration.close_ui()
        calibration.begin()
        calibration.update_dot(100, 200)
        self.assertTrue(calibration.is_active)
        self.assertEqual((calibration.dot_x, calibration.dot_y), (100, 200))
        calibration.toggle_pause()
        self.assertTrue(calibration.paused)
        calibration.toggle_pause()
        self.assertFalse(calibration.paused)
        calibration.close_ui()

    def test_scrolling_is_capped_and_release_is_not_a_click(self):
        core = self.controller
        core.handle_command('begin')
        demo = core.demo
        core.demo = None
        core.bridge.connected = True
        core.browser_verified = core.calibrated = True
        core.config.set('actuation_enabled', True)
        with patch('eyecursor.main.time.monotonic', return_value=core.engine.last_now):
            for _ in range(20):
                core.handle_command('down')
            core.handle_command('end')
        messages = list(core.bridge.outgoing.queue)
        self.assertEqual(sum(m['kind'] == 'scroll' for m in messages), 1)
        self.assertFalse(any(m['kind'] == 'execute' for m in messages))
        core.demo = demo

    def test_start_button_requests_camera_and_calibration(self):
        core = self.controller
        self.assertEqual(core.settings.start_button.text(), 'Start Sonar')
        self.assertFalse(core.started)
        original_demo = core.args.demo
        core.args.demo = False
        try:
            with patch.object(core, 'recalibrate') as calibrate:
                core.settings.start_button.click()
                calibrate.assert_called_once()
            self.assertTrue(core.started)
            self.assertTrue(core.config.get('actuation_enabled'))
        finally:
            core.args.demo = original_demo

    def test_camera_check_does_not_request_activation(self):
        core = self.controller
        original_demo = core.args.demo
        core.args.demo = False
        core.config.set('actuation_enabled', False)
        try:
            with patch.object(core, 'start_tracker') as start:
                core.check_camera()
                start.assert_called_once()
            self.assertTrue(core.checking_camera)
            self.assertFalse(core.started)
            self.assertFalse(core.config.get('actuation_enabled'))
        finally:
            core.args.demo = original_demo

    def test_check_camera_reopens_a_running_worker_and_cancels_actions(self):
        from PySide6.QtCore import QProcess

        core = self.controller
        original_worker = core.worker
        core.args.demo = False
        core.started = core.calibrated = True
        core.handle_command('begin')
        original_demo = core.demo
        core.demo = None
        core.geometry = {'name': 'test'}
        core.worker = Mock()
        core.worker.state.return_value = QProcess.Running
        try:
            with patch.object(core, 'stop_tracker') as stop:
                core.check_camera()
                stop.assert_called_once_with(restart=True)
            self.assertFalse(core.started)
            self.assertFalse(core.calibrated)
            self.assertFalse(core.actions_ready())
            self.assertFalse(core.engine.view()['ready'])
        finally:
            core.worker = original_worker
            core.demo = original_demo
            core.args.demo = True

    def test_primary_retry_reopens_camera_after_blank_feed(self):
        from PySide6.QtCore import QProcess

        core = self.controller
        original_worker = core.worker
        core.args.demo = False
        core.camera_problem = True
        core.worker = Mock()
        core.worker.state.return_value = QProcess.Running
        try:
            with patch.object(core, 'start_tracker') as start:
                core.settings.start_button.click()
                start.assert_called_once()
            self.assertTrue(core.started)
            self.assertFalse(core.calibrated)
        finally:
            core.worker = original_worker
            core.args.demo = True

    def test_worker_exit_preserves_specific_camera_error(self):
        core = self.controller
        reason = 'Camera opened but stopped delivering frames. Retry the camera check.'
        core.tracking_error(reason)
        core.worker_finished(1)
        self.assertEqual(core.settings.status.text(), reason)
        self.assertFalse(core.calibrated)
        self.assertTrue(core.camera_problem)

    def test_live_refresh_keeps_blank_camera_status_visible(self):
        core = self.controller
        demo = core.demo
        core.demo = None
        core.bridge.connected = True
        core.camera_problem = True
        reason = 'Camera connected, but the image stays blank.'
        core.settings.status.setText(reason)
        try:
            core.update_view(core.engine.last_now)
            self.assertEqual(core.settings.status.text(), reason)
        finally:
            core.demo = demo

    def test_interrupting_tracker_does_not_block_the_gui(self):
        from PySide6.QtCore import QProcess

        core = self.controller
        original = core.worker
        fake = Mock()
        fake.state.return_value = QProcess.Running
        core.worker = fake
        try:
            core.stop_tracker()
            fake.waitForFinished.assert_not_called()
            self.assertFalse(core.calibrated)
        finally:
            core.worker = original


if __name__ == '__main__':
    unittest.main()
