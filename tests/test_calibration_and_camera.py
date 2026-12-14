import json
import tempfile
import unittest

from eyecursor.calibration import CalibrationSession, profile_path, write_profile
from eyecursor.filters import PointSmoother


class FilterTests(unittest.TestCase):
    def test_filters_keep_live_settings_and_normalization(self):
        smoother = PointSmoother(0.01, 0.5, 1000, 500, asymmetric=False)
        smoother.update(10, (100, 100))
        smoother.configure(min_cutoff=4, beta=1)
        smoother.update(10.03, (120, 120))
        self.assertEqual(smoother.filter_x.min_cutoff, 4)
        self.assertEqual(smoother.filter_y.min_cutoff, 4)
        self.assertEqual(smoother.filter_x.beta, 0.001)
        self.assertEqual(smoother.filter_y.beta, 0.002)
        self.assertEqual(smoother.update(11, (900, 400)), (900, 400))


class CalibrationTests(unittest.TestCase):
    def test_every_training_and_validation_point_is_completed(self):
        session = CalibrationSession(1000, 800)
        now = 10
        events = []
        while not session.complete:
            now += 0.04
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


class CameraFreshnessTests(unittest.TestCase):
    def test_camera_that_never_delivers_frames_exits_and_reports_failure(self):
        import sys
        from types import SimpleNamespace
        from unittest.mock import Mock, patch

        from eyecursor.camera import Camera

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

        from eyecursor.camera import Camera

        camera = Camera()

        class Device:
            reads = 0
            released = False

            def isOpened(self):
                return True

            def set(self, *_):
                pass

            def read(self):
                self.reads += 1
                if self.reads == 1:
                    return True, 'frame'
                camera.stop_event.set()
                return False, None

            def release(self):
                self.released = True

        device = Device()
        api = SimpleNamespace(VideoCapture=lambda _: device, CAP_PROP_BUFFERSIZE=38)
        with patch.dict(sys.modules, {'cv2': api}):
            camera._capture()
        self.assertIsNone(camera.snapshot())
        self.assertEqual(camera.sequence, 1)
        self.assertTrue(device.released)


if __name__ == '__main__':
    unittest.main()
