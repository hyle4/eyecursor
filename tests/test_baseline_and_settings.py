import json
from pathlib import Path
import tempfile
import unittest
from calibration import CalibrationSession, profile_path, write_profile
from config import ConfigManager
from dwell_clicker import ActionManager
from filters import PointSmoother
from bridge import Bridge, MemoryBridge, packet


class BaselineTests(unittest.TestCase):
    def test_dwell_has_one_owner_and_no_repeat(self):
        now, calls = [10.0], []
        class Mouse:
            def click(self):
                calls.append('click')
        clicker = ActionManager(Mouse(), clock=lambda: now[0])
        self.assertFalse(clicker.update(100, 100))
        now[0] = 12
        self.assertTrue(clicker.update(100, 100))
        now[0] = 14
        self.assertFalse(clicker.update(100, 100))
        self.assertEqual(calls, [])

    def test_blinks_cannot_click_or_toggle_scroll(self):
        now = [10.0]
        clicker = ActionManager(clock=lambda: now[0])
        clicker.update(100, 100)
        for stamp in (12, 12.5, 13, 13.5):
            now[0] = stamp
            self.assertFalse(clicker.update(100, 100, True))
        self.assertFalse(clicker.scroll_mode)
        self.assertFalse(clicker.update(100, 100))

    def test_filters_keep_live_settings_and_normalization(self):
        smoother = PointSmoother(.01, .5, 1000, 500, asymmetric=False)
        smoother.update(10, (100, 100))
        smoother.configure(min_cutoff=4, beta=1)
        smoother.update(10.03, (120, 120))
        self.assertEqual(smoother.filter_x.min_cutoff, 4)
        self.assertEqual(smoother.filter_y.min_cutoff, 4)
        self.assertEqual(smoother.filter_x.beta, .001)
        self.assertEqual(smoother.filter_y.beta, .002)
        self.assertEqual(smoother.update(11, (900, 400)), (900, 400))


class SettingsTests(unittest.TestCase):
    def test_legacy_key_migration_and_atomic_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'settings.json'
            path.write_text('{"dwell_time_sec": 2.5}')
            config = ConfigManager(path)
            self.assertEqual(config.get('dwell_time_seconds'), 2.5)
            config.set('acquisition_ms', 200)
            config.save()
            self.assertEqual(ConfigManager(path).get('acquisition_ms'), 200)
            self.assertNotIn('dwell_time_sec', json.loads(path.read_text()))

    def test_invalid_and_corrupt_settings_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'settings.json'
            path.write_text('invalid json')
            config = ConfigManager(path)
            self.assertFalse(config.get('actuation_enabled'))
            for key, value in [('sample_age_ms', 2000), ('sample_age_ms', float('nan')),
                               ('acquisition_ms', True), ('theme', 'unknown'),
                               ('actuation_enabled', 1), ('camera_index', 1.5)]:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    config.set(key, value)

    def test_configuration_does_not_write_on_import_or_load(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)/'missing.json'
            ConfigManager(path)
            self.assertFalse(path.exists())


class CalibrationTests(unittest.TestCase):
    def test_every_training_and_validation_point_is_completed(self):
        session = CalibrationSession(1000, 800)
        now = 10
        events = []
        while not session.complete:
            now += .04
            event = session.collect([1, 2], session.point, now)
            if event:
                events.append(event)
        self.assertEqual(session.index, 9)
        self.assertEqual(len(session.features), 150)
        self.assertEqual(len(session.errors), 80)
        self.assertEqual(events.count('fit'), 1)
        self.assertEqual(events.count('validate'), 1)

    def test_pause_and_blink_do_not_collect_samples(self):
        session = CalibrationSession(1000, 800)
        session.collect([1, 2], None, 10)
        session.set_paused(True, 10)
        session.collect([1, 2], None, 40)
        self.assertEqual(session.count, 0)
        session.set_paused(False, 40)
        session.collect([1, 2], None, 40.3, True)
        self.assertEqual(session.count, 0)
        session.collect([1, 2], None, 40.4)
        self.assertEqual(session.count, 0)
        session.collect([1, 2], None, 40.6)
        self.assertEqual(session.count, 1)

    def test_timeout_never_completes_calibration(self):
        session = CalibrationSession(1000, 800)
        session.collect(None, None, 10)
        self.assertEqual(session.collect(None, None, 26), 'timeout')
        self.assertFalse(session.complete)
        self.assertTrue(session.failed)

    def test_profiles_are_separated_by_display_and_camera(self):
        self.assertNotEqual(profile_path({'camera': 0}), profile_path({'camera': 1}))
        with tempfile.TemporaryDirectory() as directory:
            path = profile_path({'camera': 0}, directory)
            write_profile(path, {'version': 1, 'mean': [1, 2]})
            self.assertEqual(json.loads(path.read_text())['mean'], [1, 2])


class TransportTests(unittest.TestCase):
    def test_private_directory_required_without_modifying_shared_parent(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory)
            path.chmod(0o755)
            with self.assertRaises(ValueError):
                Bridge(path/'control.sock').start()
            self.assertEqual(path.stat().st_mode & 0o777, 0o755)

    def test_packets_are_versioned_and_bounded(self):
        self.assertEqual(json.loads(packet({'kind': 'command'}))['version'], 1)
        with self.assertRaises(ValueError):
            packet({'data': 'x'*300000})
        with self.assertRaises(ValueError):
            packet({'data': float('nan')})

    def test_slow_consumer_disables_transport(self):
        bridge = MemoryBridge()
        bridge.connected = True
        for _ in range(64):
            self.assertTrue(bridge.send({'kind': 'preview'}))
        self.assertFalse(bridge.send({'kind': 'execute'}))
        self.assertFalse(bridge.connected)


class CameraFreshnessTests(unittest.TestCase):
    def test_camera_that_never_delivers_frames_exits_and_reports_failure(self):
        import sys
        from types import SimpleNamespace
        from unittest.mock import Mock, patch
        from camera import Camera
        camera = Camera()
        device = Mock()
        device.isOpened.return_value = True
        device.read.return_value = (False, None)
        api = SimpleNamespace(VideoCapture=lambda _: device, CAP_PROP_BUFFERSIZE=38)
        with patch.dict(sys.modules, {'cv2': api}), patch.object(camera.stop_event, 'wait'):
            with self.assertRaisesRegex(RuntimeError, 'stopped delivering frames'):
                camera.start()
            camera.stop()
        self.assertIsNone(camera.snapshot())
        self.assertEqual(camera.fps, 0)
        self.assertFalse(camera.thread.is_alive())
        device.release.assert_called_once()

    def test_capture_failure_clears_previous_frame_and_releases_device(self):
        import sys
        from types import SimpleNamespace
        from unittest.mock import patch
        from camera import Camera
        camera = Camera()
        class Device:
            reads = 0
            released = False
            def isOpened(self): return True
            def set(self, *_): pass
            def read(self):
                self.reads += 1
                if self.reads == 1:
                    return True, 'frame'
                camera.stop_event.set()
                return False, None
            def release(self): self.released = True
        device = Device()
        api = SimpleNamespace(VideoCapture=lambda _: device, CAP_PROP_BUFFERSIZE=38)
        with patch.dict(sys.modules, {'cv2': api}):
            camera._capture()
        self.assertIsNone(camera.snapshot())
        self.assertEqual(camera.sequence, 1)
        self.assertTrue(device.released)


if __name__ == '__main__':
    unittest.main()
