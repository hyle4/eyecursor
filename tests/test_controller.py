# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import os

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
os.environ['QT_QPA_PLATFORMTHEME'] = ''
os.environ['QT_STYLE_OVERRIDE'] = 'Fusion'
import contextlib
import io
import json
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

try:
    from PySide6.QtCore import QByteArray, QEvent, QPoint, QProcess, Qt
    from PySide6.QtGui import QKeyEvent
    from PySide6.QtWidgets import QApplication

    from eyecursor.main import Controller
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, 'Qt packages unavailable')
class GuiIntegrationTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def make_controller(self, **overrides):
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
        for name, value in overrides.items():
            setattr(args, name, value)
        controller = Controller(self.app, args)
        controller.timer.stop()
        self.extra.append(controller)
        return controller

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.extra = []
        cache = patch.dict('os.environ', {'XDG_CACHE_HOME': str(Path(self.directory.name) / 'k')})
        cache.start()
        self.addCleanup(cache.stop)
        self.controller = self.make_controller()
        self.extra.clear()
        self.controller.timer.stop()
        self.app.processEvents()
        bounds = self.controller.demo.targets()[0].bounds
        self.controller.demo_point = QPoint(
            int(bounds.x + bounds.width / 2), int(bounds.y + bounds.height / 2)
        )
        self.controller.engine.acquisition = 0
        self.controller.tick()

    def tearDown(self):
        for controller in (self.controller, *self.extra):
            controller.shutdown()
            if controller.demo:
                controller.demo.hide()
            controller.settings.hide()
        self.directory.cleanup()

    def key(self, kind, key, repeated=False):
        return QKeyEvent(kind, key, Qt.KeyboardModifier.NoModifier, '', repeated)

    def test_keyboard_press_release_activates_once_and_clears_preview(self):
        core = self.controller
        core.eventFilter(core.demo, self.key(QEvent.Type.KeyPress, Qt.Key.Key_F8))
        self.assertTrue(core.engine.view()['ready'])
        for _ in range(3):
            core.eventFilter(core.demo, self.key(QEvent.Type.KeyPress, Qt.Key.Key_F8, True))
        core.eventFilter(core.demo, self.key(QEvent.Type.KeyRelease, Qt.Key.Key_F8))
        core.eventFilter(core.demo, self.key(QEvent.Type.KeyRelease, Qt.Key.Key_F8))
        self.assertEqual(core.demo.activations, 1)
        self.assertFalse(core.engine.view()['active'])

    def test_escape_cancels_without_activating_a_local_control(self):
        core = self.controller
        core.eventFilter(core.demo, self.key(QEvent.Type.KeyPress, Qt.Key.Key_F8))
        core.eventFilter(core.demo, self.key(QEvent.Type.KeyPress, Qt.Key.Key_Escape))
        core.eventFilter(core.demo, self.key(QEvent.Type.KeyRelease, Qt.Key.Key_F8))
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
            self.assertFalse(core.config.get('actuation_enabled'))
        finally:
            core.args.demo = original_demo

    def test_enable_actions_flag_lasts_for_this_run_only(self):
        core = self.make_controller(enable_actions=True)
        demo = core.demo
        core.demo = None
        core.args.demo = False
        core.calibrated = core.browser_verified = True
        core.bridge.connected = True
        try:
            self.assertTrue(core.settings.enable_actions.isChecked())
            self.assertTrue(core.actions_ready())
            self.assertFalse(core.config.get('actuation_enabled'))
            core.save_timer.stop()
            core.config.save()
            saved = json.loads(core.config.config_path.read_text())
            self.assertFalse(saved['actuation_enabled'])
            core.settings.enable_actions.setChecked(False)
            self.assertFalse(core.actions_ready())
        finally:
            core.args.demo = True
            core.demo = demo

    def test_start_keeps_preview_only_and_a_saved_actions_choice(self):
        core = self.controller
        demo = core.demo
        core.demo = None
        core.args.demo = False
        core.calibrated = core.browser_verified = True
        core.bridge.connected = True
        for saved in (False, True):
            core.settings.enable_actions.setChecked(saved)
            with patch.object(core, 'recalibrate'):
                core.settings.start_button.click()
            self.assertEqual(core.config.get('actuation_enabled'), saved)
            self.assertEqual(core.settings.enable_actions.isChecked(), saved)
            self.assertEqual(core.actions_ready(), saved)
        core.args.demo = True
        core.demo = demo

    def test_reduced_accuracy_calibration_says_so(self):
        core = self.controller
        with patch.object(core, 'set_status') as status:
            core.on_calibrated({'p95_error_px': 190.0, 'reduced_accuracy': True})
        self.assertTrue(core.calibrated)
        self.assertIn('reduced accuracy (190 px)', status.call_args[0][0])
        with patch.object(core, 'set_status') as status:
            core.on_calibrated({'p95_error_px': 90.0, 'reduced_accuracy': False})
        status.assert_not_called()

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
        original_worker = core.tracker.process
        core.args.demo = False
        core.started = core.calibrated = True
        core.handle_command('begin')
        original_demo = core.demo
        core.demo = None
        core.geometry = {'name': 'test'}
        core.tracker.process = Mock()
        core.tracker.process.state.return_value = QProcess.ProcessState.Running
        try:
            with patch.object(core, 'stop_tracker') as stop:
                core.check_camera()
                stop.assert_called_once_with(restart=True)
            self.assertFalse(core.started)
            self.assertFalse(core.calibrated)
            self.assertFalse(core.actions_ready())
            self.assertFalse(core.engine.view()['ready'])
        finally:
            core.tracker.process = original_worker
            core.demo = original_demo
            core.args.demo = True

    def test_primary_retry_reopens_camera_after_blank_feed(self):
        core = self.controller
        original_worker = core.tracker.process
        core.args.demo = False
        core.camera_problem = True
        core.tracker.process = Mock()
        core.tracker.process.state.return_value = QProcess.ProcessState.Running
        try:
            with patch.object(core, 'start_tracker') as start:
                core.settings.start_button.click()
                start.assert_called_once()
            self.assertTrue(core.started)
            self.assertFalse(core.calibrated)
        finally:
            core.tracker.process = original_worker
            core.args.demo = True

    def test_worker_exit_preserves_specific_camera_error(self):
        core = self.controller
        reason = 'Camera opened but stopped delivering frames. Retry the camera check.'
        core.tracking_error(reason)
        core.tracker.handle_finished(1)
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
        core = self.controller
        original = core.tracker.process
        fake = Mock()
        fake.state.return_value = QProcess.ProcessState.Running
        core.tracker.process = fake
        try:
            core.stop_tracker()
            fake.waitForFinished.assert_not_called()
            self.assertFalse(core.calibrated)
        finally:
            core.tracker.process = original

    # Regression tests for the controller correctness audit -------------------------------

    def test_shutdown_completes_when_benchmark_output_cannot_be_written(self):
        blocker = Path(self.directory.name) / 'not-a-directory'
        blocker.write_text('file')
        core = self.make_controller(benchmark_output=blocker / 'metrics.json')
        stderr = io.StringIO()
        with (
            contextlib.redirect_stderr(stderr),
            patch.object(core.app, 'quit') as quit_app,
            patch.object(core.tray, 'hide') as hide_tray,
        ):
            core.shutdown()
        quit_app.assert_called_once()
        hide_tray.assert_called_once()
        self.assertIn('Benchmark metrics could not be saved', stderr.getvalue())
        self.assertTrue(core.failed)

    def test_shutdown_quits_even_when_a_step_raises(self):
        core = self.make_controller()
        with (
            contextlib.redirect_stderr(io.StringIO()) as stderr,
            patch.object(core.tracker, 'close', side_effect=RuntimeError('boom')),
            patch.object(core.app, 'quit') as quit_app,
            patch.object(core.link, 'close') as close_link,
        ):
            core.shutdown()
        quit_app.assert_called_once()
        close_link.assert_called_once()
        self.assertIn('boom', stderr.getvalue())

    def test_malformed_helper_messages_are_dropped_and_the_queue_keeps_draining(self):
        core = self.controller
        incoming = core.bridge.incoming
        for message in (
            'not an object',
            {'kind': 'result'},
            {'kind': 'result', 'success': 'yes', 'latency_ms': 1},
            {'kind': 'result', 'success': True, 'latency_ms': 'fast'},
            {'kind': 'context', 'window': 'w'},
            {'kind': 'context', 'window': 'w', 'geometry': 'wide'},
            {'kind': 'scroll_result'},
            {'kind': 'command', 'name': 7},
            {'kind': 'targets', 'window': 'w'},
            {'kind': 'result', 'success': True, 'latency_ms': 12.5},
        ):
            incoming.put(message)
        with self.assertLogs('eyecursor.desktop_link', 'WARNING') as logs:
            core.tick()
        self.assertTrue(incoming.empty())
        self.assertEqual(core.metrics.counts['successful_actions'], 1)
        self.assertEqual(list(core.metrics.dispatch_latencies), [12.5])
        self.assertGreaterEqual(len(logs.output), 8)

    def feed_worker(self, core, data):
        process = Mock()
        process.state.return_value = QProcess.ProcessState.Running
        process.readAllStandardOutput.return_value = QByteArray(data)
        core.tracker.process = process
        core.tracker.read_output()

    def test_worker_backlog_larger_than_the_line_limit_is_not_invalid_output(self):
        core = self.controller
        line = json.dumps({'kind': 'metrics', 'fps': 30, 'frame_age_ms': 12}).encode() + b'\n'
        seen = []
        core.tracker.metrics.connect(lambda fps, age: seen.append((fps, age)))
        self.feed_worker(core, line * 3000)
        self.assertGreater(len(line) * 3000, 65536)
        self.assertEqual(core.tracking_failure, '')
        self.assertEqual(seen, [(30.0, 12.0)] * 3000)

    def test_worker_output_ignores_noise_but_reports_runaway_lines(self):
        core = self.controller
        self.feed_worker(core, b'INFO: loaded model\n[1, 2]\n{"kind": "mystery"}\n')
        self.assertEqual(core.tracking_failure, '')
        with self.assertLogs('eyecursor.tracker_process', 'WARNING'):
            self.feed_worker(core, b'{"kind": "metrics", "fps": "fast", "frame_age_ms": 1}\n')
        self.assertEqual(core.tracking_failure, '')
        self.feed_worker(core, b'x' * 70000)
        self.assertEqual(core.tracking_failure, 'Invalid tracker output')

    def test_bridge_start_failure_falls_back_to_the_memory_bridge(self):
        with patch('eyecursor.desktop_link.Bridge.start', side_effect=OSError('no socket')):
            core = self.make_controller(demo=False, headless=False)
        with patch.object(core.link, 'start_helper') as start_helper:
            core.start_mode()
        start_helper.assert_not_called()
        self.assertIn('no socket', core.link.error)
        self.assertIn('no socket', core.settings.status.text())
        self.assertFalse(core.link.connected)

    def test_corrupt_settings_warning_is_shown_at_startup(self):
        path = Path(self.directory.name) / 'broken.json'
        path.write_text('{ not json')
        for demo in (True, False):
            core = self.make_controller(config=path, demo=demo)
            self.assertTrue(core.config.warning)
            core.update_view(0.0)
            self.assertIn(core.config.warning, core.settings.status.text())

    def test_labels_and_local_keys_follow_the_configured_trigger(self):
        core = self.make_controller(demo=False)
        self.assertEqual(core.engine.trigger_label, 'F8')
        self.assertIn('Hold F8', core.settings.instructions.text())
        core.configure('trigger_key', 'Pause')
        self.assertEqual(core.engine.trigger_label, 'Pause')
        self.assertIn('Hold Pause', core.settings.instructions.text())
        self.assertIn('hold Pause', core.tray.toolTip())
        self.assertEqual(core.engine.view()['message'], 'Hold Pause to select')
        core.calibrated = True
        key_press = QEvent.Type.KeyPress
        self.assertFalse(core.eventFilter(core, self.key(key_press, Qt.Key.Key_F8)))
        self.assertEqual(core.metrics.counts['attempts'], 0)
        self.assertTrue(core.eventFilter(core, self.key(key_press, Qt.Key.Key_Pause)))
        self.assertEqual(core.metrics.counts['attempts'], 1)

    def test_unchanged_status_and_description_are_not_rewritten(self):
        core = self.controller
        core.update_view(core.engine.last_now)
        status = core.settings.status
        with (
            patch.object(status, 'setText', wraps=status.setText) as set_text,
            patch.object(
                status, 'setAccessibleDescription', wraps=status.setAccessibleDescription
            ) as describe,
        ):
            for _ in range(10):
                core.update_view(core.engine.last_now)
            set_text.assert_not_called()
            describe.assert_not_called()
            core.set_status('Something new')
            set_text.assert_called_once_with('Something new')
            describe.assert_called_once_with('Something new')

    def test_smoke_screenshot_goes_to_the_cache_directory(self):
        core = self.controller
        core.save_screenshot(core.demo)
        cache = Path(self.directory.name) / 'k' / 'eyecursor'
        self.assertTrue((cache / 'sonar-demo.png').is_file())

    def test_closing_the_playground_window_shuts_the_controller_down(self):
        core = self.make_controller()
        self.assertFalse(hasattr(core.demo, 'on_close'))
        with patch.object(core.app, 'quit') as quit_app:
            core.demo.close()
        self.assertTrue(core.stopping)
        quit_app.assert_called_once()

    def test_controller_passes_high_contrast_to_the_playground_preview(self):
        core = self.controller
        with patch.object(core.preview, 'set_view', wraps=core.preview.set_view) as set_view:
            core.update_view(core.engine.last_now)
            self.assertIs(set_view.call_args.args[1], False)
            core.configure('high_contrast', True)
            core.update_view(core.engine.last_now)
            self.assertIs(set_view.call_args.args[1], True)
            self.assertTrue(core.preview.high_contrast)
            core.configure('high_contrast', False)
            core.update_view(core.engine.last_now)
            self.assertIs(set_view.call_args.args[1], False)
            self.assertFalse(core.preview.high_contrast)

    def test_preview_draws_high_contrast_and_long_labels_without_overflow(self):
        core = self.controller
        core.demo.show()
        core.handle_command('begin')
        view = core.current_view()
        self.assertTrue(view['active'])
        view['selected']['label'] = 'A very long control name ' * 6
        core.preview.set_view(view, True)
        self.assertTrue(core.preview.high_contrast)
        image = core.preview.grab()
        self.assertFalse(image.isNull())


if __name__ == '__main__':
    unittest.main()
