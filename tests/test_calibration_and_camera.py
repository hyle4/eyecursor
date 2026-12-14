# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import json
import math
import os
import stat
import struct
import sys
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

from eyecursor import camera as camera_module
from eyecursor.calibration import (
    HEAD_BLOCK,
    HEAD_DIRECTION_SECONDS,
    HEAD_DIRECTIONS,
    HEAD_MOTION_LIMIT,
    HEAD_SAMPLES,
    HEAD_STEP,
    HEAD_TURN,
    TOTAL,
    TRAINING,
    CalibrationSession,
    calibration_advice,
    profile_path,
    prune_profiles,
    quarantine_profile,
    robust_blocks,
    write_profile,
)
from eyecursor.camera import Camera, stable_device_id
from eyecursor.filters import OneEuroFilter, PointSmoother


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

    def test_invalid_parameters_are_rejected_everywhere(self):
        bad_cutoffs = (0, -1, math.nan, math.inf, -math.inf, True, '4', None)
        for value in bad_cutoffs:
            with self.subTest(cutoff=value):
                with self.assertRaises(ValueError):
                    PointSmoother(value, 0.5, 1000, 500)
                with self.assertRaises(ValueError):
                    OneEuroFilter(0, 0, min_cutoff=value)
                with self.assertRaises(ValueError):
                    OneEuroFilter(0, 0, d_cutoff=value)
        for value in (-0.1, math.nan, math.inf, True, '1'):
            with self.subTest(beta=value):
                with self.assertRaises(ValueError):
                    PointSmoother(1, value, 1000, 500)
                with self.assertRaises(ValueError):
                    OneEuroFilter(0, 0, beta=value)
        with self.assertRaises(ValueError):
            PointSmoother(1, 0.5, 0, 500)

    def test_invalid_configure_changes_nothing(self):
        smoother = PointSmoother(2, 0.5, 1000, 500, asymmetric=False)
        smoother.update(10, (100, 100))
        for cutoff, beta in ((0, None), (-3, 1), (math.nan, None), (5, -1), (5, math.inf)):
            with self.subTest(cutoff=cutoff, beta=beta):
                with self.assertRaises(ValueError):
                    smoother.configure(cutoff, beta)
                self.assertEqual((smoother.min_cutoff, smoother.beta), (2, 0.5))
                self.assertEqual(smoother.filter_x.min_cutoff, 2)
        smoother.configure(beta=0)
        self.assertEqual(smoother.beta, 0)

    def test_filter_ignores_nonfinite_samples_and_times(self):
        smoother = PointSmoother(1, 0.5, 1000, 500)
        smoother.update(1, (100, 100))
        x, y = smoother.update(1.01, (math.nan, math.inf))
        self.assertEqual((x, y), (100, 100))
        x, y = smoother.update(1.02, (110, 110))
        self.assertTrue(math.isfinite(x) and math.isfinite(y))
        self.assertTrue(math.isfinite(smoother.filter_x(math.nan, 5)))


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
        self.assertEqual(session.index, TOTAL)
        # 4 block means per grid point, then the head step's shorter blocks.
        self.assertGreaterEqual(len(session.head_rows), HEAD_SAMPLES // HEAD_BLOCK)
        self.assertEqual(len(session.features), 36 + len(session.head_rows))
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

    def test_profiles_live_in_a_private_directory_with_private_files(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'state' / 'profiles' / 'p.json'
            write_profile(path, {'version': 1})
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(os.listdir(path.parent), ['p.json'])

    def test_directory_left_open_by_an_older_version_is_tightened(self):
        with tempfile.TemporaryDirectory() as root:
            directory = Path(root) / 'profiles'
            directory.mkdir(mode=0o755)
            directory.chmod(0o755)
            write_profile(directory / 'p.json', {'version': 1})
            self.assertEqual(stat.S_IMODE(directory.stat().st_mode), 0o700)

    def test_failed_write_leaves_no_temporary_file(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'p.json'
            with self.assertRaises(ValueError):
                write_profile(path, {'bad': math.nan})
            self.assertEqual(os.listdir(root), [])

    def test_quarantine_renames_or_deletes_and_tolerates_missing_files(self):
        with tempfile.TemporaryDirectory() as root:
            path = Path(root) / 'p.json'
            path.write_text('{}')
            self.assertTrue(quarantine_profile(path))
            self.assertFalse(path.exists())
            self.assertTrue((Path(root) / 'p.invalid').exists())
            self.assertFalse(quarantine_profile(path))
            path.write_text('{}')
            self.assertTrue(quarantine_profile(path, delete=True))
            self.assertEqual(sorted(os.listdir(root)), ['p.invalid'])

    def test_prune_removes_only_old_profile_files(self):
        with tempfile.TemporaryDirectory() as root:
            old = Path(root) / ('a' * 24 + '.json')
            invalid = Path(root) / ('b' * 24 + '.invalid')
            fresh = Path(root) / ('c' * 24 + '.json')
            other = Path(root) / 'notes.txt'
            for item in (old, invalid, fresh, other):
                item.write_text('x')
            stale = time.time() - 8 * 86400
            for item in (old, invalid, other):
                os.utime(item, (stale, stale))
            self.assertEqual(prune_profiles(root), 2)
            self.assertEqual(sorted(os.listdir(root)), [fresh.name, 'notes.txt'])
            self.assertEqual(prune_profiles(Path(root) / 'missing'), 0)


class DeviceIdentityTests(unittest.TestCase):
    def layout(self, root):
        dev = Path(root) / 'dev'
        for name in ('video0', 'video1', 'video2'):
            (dev / name).parent.mkdir(parents=True, exist_ok=True)
            (dev / name).write_text('')
        by_id, by_path = dev / 'v4l' / 'by-id', dev / 'v4l' / 'by-path'
        by_id.mkdir(parents=True)
        by_path.mkdir(parents=True)
        (by_id / 'usb-Cam_1234-video-index0').symlink_to('../../video0')
        (by_id / 'usb-Cam_1234-video-index1').symlink_to('../../video1')
        (by_path / 'pci-0000:00:14.0-usb-0:2:1.0-video-index0').symlink_to('../../video0')
        (by_path / 'pci-0000:00:14.0-usb-0:3:1.0-video-index0').symlink_to('../../video2')
        return dev

    def test_prefers_by_id_then_by_path_then_index(self):
        with tempfile.TemporaryDirectory() as root:
            dev = self.layout(root)
            args = (dev, dev / 'v4l')
            self.assertEqual(stable_device_id(0, *args), 'by-id:usb-Cam_1234-video-index0')
            self.assertEqual(stable_device_id(1, *args), 'by-id:usb-Cam_1234-video-index1')
            self.assertEqual(
                stable_device_id(2, *args), 'by-path:pci-0000:00:14.0-usb-0:3:1.0-video-index0'
            )
            self.assertEqual(stable_device_id(7, *args), 'index:7')
            self.assertEqual(stable_device_id(0, Path(root) / 'none', dev / 'v4l'), 'index:0')

    def test_replugged_camera_keeps_identity_when_its_index_moves(self):
        with tempfile.TemporaryDirectory() as root:
            dev = self.layout(root)
            before = stable_device_id(0, dev, dev / 'v4l')
            link = dev / 'v4l' / 'by-id' / 'usb-Cam_1234-video-index0'
            link.unlink()
            link.symlink_to('../../video2')
            self.assertEqual(stable_device_id(2, dev, dev / 'v4l'), before)
            self.assertNotEqual(stable_device_id(0, dev, dev / 'v4l'), before)


class CameraFreshnessTests(unittest.TestCase):
    def test_timeouts_are_constructor_parameters_with_a_safe_default(self):
        camera = Camera()
        self.assertGreaterEqual(camera.start_timeout, 10)
        self.assertGreaterEqual(camera.stop_timeout, 2)
        custom = Camera(2, start_timeout=0.5, stop_timeout=0.25)
        self.assertEqual((custom.start_timeout, custom.stop_timeout), (0.5, 0.25))

    def test_slow_open_times_out_and_stop_reports_a_thread_that_is_still_alive(self):
        gate = threading.Event()
        device = Mock()
        device.isOpened.return_value = True
        device.read.side_effect = lambda: (gate.wait(10), (False, None))[1]
        api = SimpleNamespace(VideoCapture=lambda _: device, CAP_PROP_BUFFERSIZE=38)
        camera = Camera(start_timeout=0.05, stop_timeout=0.05)
        with patch.dict(sys.modules, {'cv2': api}):
            with self.assertRaisesRegex(RuntimeError, 'did not respond'):
                camera.start()
            self.assertFalse(camera.stop())
            device.release.assert_not_called()
            gate.set()
            camera.stop_timeout = 5
            self.assertTrue(camera.stop())
            self.assertTrue(camera.stop())
        device.release.assert_called_once()

    def test_stop_before_start_and_after_clean_exit_report_success(self):
        self.assertTrue(Camera().stop())
        camera = Camera()
        device = Mock()
        device.isOpened.return_value = True
        device.read.return_value = (True, 'frame')
        api = SimpleNamespace(VideoCapture=lambda _: device, CAP_PROP_BUFFERSIZE=38)
        with patch.dict(sys.modules, {'cv2': api}):
            camera.start()
            self.assertTrue(camera.stop())
            self.assertTrue(camera.stop())
        device.release.assert_called_once()
        self.assertIsNone(camera.snapshot())

    def test_capture_constructor_failure_fails_fast_and_cleanly(self):
        def broken(_):
            raise RuntimeError('driver exploded')

        api = SimpleNamespace(VideoCapture=broken, CAP_PROP_BUFFERSIZE=38)
        camera = Camera(start_timeout=5)
        started = time.monotonic()
        with patch.dict(sys.modules, {'cv2': api}):
            with self.assertRaisesRegex(RuntimeError, 'Camera feed stopped'):
                camera.start()
            self.assertTrue(camera.stop())
        self.assertLess(time.monotonic() - started, 2)

    def test_release_runs_exactly_once_even_when_requested_twice(self):
        camera = Camera()
        device = Mock()
        camera._release(device)
        camera._release(device)
        device.release.assert_called_once()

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


class CalibrationStatisticsTests(unittest.TestCase):
    def test_outliers_are_dropped_before_block_averaging(self):
        samples = [[0.1, 0.0, -0.1, 0.0]] * 24 + [[0.9, 0.9, 0.9, 0.9]] * 3
        blocks = robust_blocks(samples)
        self.assertEqual(len(blocks), 4)
        for block in blocks:
            self.assertEqual([round(float(v), 6) for v in block], [0.1, 0.0, -0.1, 0.0])

    def test_saccade_frames_after_a_marker_moves_are_not_training_samples(self):
        session = CalibrationSession(1000, 800)
        now = 10.0
        while session.index == 0:
            now += 0.1
            session.collect([0.0, 0.0], None, now)
        first = session.point
        session.collect([9.0, 9.0], None, now + 0.1)  # eyes still on the previous marker
        session.collect([9.0, 9.0], None, now + 0.5)
        self.assertEqual(session.count, 0)
        self.assertEqual(session.labels[-1], (500.0, 400.0))
        self.assertNotEqual(first, (500.0, 400.0))

    def test_validation_scores_gaze_through_the_live_smoother(self):
        session = CalibrationSession(1000, 800, smoother=PointSmoother(4.0, 0.5, 1000, 800))
        session.index, now = TRAINING, 10.0
        target = session.point
        jitter = [(40.0, -40.0), (-40.0, 40.0)]
        while session.index == TRAINING:
            now += 0.1
            dx, dy = jitter[int(now * 10) % 2]
            session.collect([0.0] * 10, (target[0] + dx, target[1] + dy), now)
        worst = max(math.hypot(x, y) for x, y in session.errors)
        self.assertLess(worst, math.hypot(40, 40))  # smoothed, unlike the raw samples

    def test_advice_names_the_measured_problem(self):
        ok = calibration_advice(fps=30, brightness=120, lost_fraction=0.0, head_motion=0.0)
        self.assertIn('keep your head still', ok)
        moving = calibration_advice(
            fps=30, brightness=120, lost_fraction=0.0, head_motion=HEAD_MOTION_LIMIT * 2
        )
        self.assertTrue(moving.startswith('Keep your head still and move only your eyes'))
        slow = calibration_advice(fps=10, brightness=120, lost_fraction=0.5, head_motion=0.0)
        self.assertIn('camera ran at 10 fps', slow)
        self.assertIn('eyes were often not found', slow)
        self.assertIn(
            'image is dark',
            calibration_advice(fps=30, brightness=30, lost_fraction=0.0, head_motion=0.0),
        )
        self.assertNotIn('lighting', ok)

    def test_samples_outside_the_head_box_are_not_used(self):
        session = CalibrationSession(1000, 800)
        still = [0.0] * 4 + [0.0, 0.0, 1.0, 1.0] + [0.3, 0.3]
        now = 10.0
        for _ in range(30):  # sets the reference pose, then settles and samples
            now += 0.05
            session.collect(still, None, now)
        progress = (session.index, session.count)
        lowered = [0.0] * 4 + [0.0, 0.05, 1.0, 1.0] + [0.3, 0.3]
        for _ in range(5):
            now += 0.05
            session.collect(lowered, None, now)
        self.assertEqual((session.index, session.count), progress)
        self.assertIn('Move your head a little up', session.progress().message)
        closer_right = [0.0] * 4 + [-0.05, 0.0, 0.9, 0.9] + [0.3, 0.3]
        session.collect(closer_right, None, now + 0.05)
        self.assertIn('right and back', session.hint)
        back = now + 0.1
        session.collect(still, None, back)
        session.collect(still, None, back + 0.5)  # eyes still returning from the hint text
        self.assertEqual((session.index, session.count), progress)
        for step in range(1, 10):
            session.collect(still, None, back + 0.6 + step * 0.05)
        self.assertGreater((session.index, session.count), progress)
        self.assertIsNone(session.hint)
        self.assertEqual(session.progress().message, 'Look comfortably toward the marker')

    def head_frame(self, yaw=0.0, pitch=0.0, offset=0.0):
        return [0.0] * 4 + [offset, 0.0, 1.0, 1.0] + [0.3, 0.3, yaw, pitch, 0.0, 0.0]

    def test_head_step_guides_each_direction_until_the_head_turns(self):
        session = CalibrationSession(1000, 800)
        session.index, now = HEAD_STEP, 10.0
        self.assertEqual(session.point, (500.0, 400.0))
        session.reference = [0.0, 0.0, 1.0, 1.0]  # the grid's head position
        pose = {'left': (-0.1, 0.0), 'right': (0.1, 0.0), 'up': (0.0, -0.1), 'down': (0.0, 0.1)}
        asked, event, head = [], None, [0.0, 0.0]
        while event is None:
            now += 1 / 15
            message = session.progress().message
            direction = message.rsplit(' ', 1)[-1]
            if not asked or asked[-1] != direction:
                asked.append(direction)
            for axis in (0, 1):  # the head turns toward the request at 0.2 rad/s
                step = pose[direction][axis] - head[axis]
                head[axis] += max(-0.2 / 15, min(0.2 / 15, step))
            # A turned head moves its bounding box far outside the head box.
            event = session.collect(self.head_frame(*head, offset=head[0]), None, now)
        self.assertEqual(asked, [name for name, _, _ in HEAD_DIRECTIONS])
        self.assertTrue(message.startswith('Keep your eyes on the dot'))
        self.assertEqual(event, 'fit')
        self.assertLess(now - 10.0, 2 * HEAD_DIRECTION_SECONDS)  # turns, not timeouts
        self.assertEqual(session.out_of_box, 0)
        self.assertEqual(session._heads, [])  # intended movement is not head motion
        self.assertTrue(session.labels and set(session.labels) == {(500.0, 400.0)})
        self.assertEqual(len(session.features), len(session.head_rows))
        report = session.report()
        self.assertEqual(report['training'], [])
        self.assertEqual(report['head_step']['n'], len(session.head_rows))
        # Both axes captured at least the requested turn, after block averaging.
        self.assertGreater(min(report['head_step']['range'][10:12]), HEAD_TURN)

    def test_head_step_finishes_when_the_head_cannot_turn(self):
        session = CalibrationSession(1000, 800)
        session.index, now, event = HEAD_STEP, 10.0, None
        while event is None:
            now += 1 / 15
            event = session.collect(self.head_frame(), None, now)
        self.assertEqual(event, 'fit')
        expected = len(HEAD_DIRECTIONS) * HEAD_DIRECTION_SECONDS
        # Settle, then each direction's time, which ends at the next frame.
        self.assertAlmostEqual(now - 10.0, expected + 0.6, delta=0.6)
        self.assertGreaterEqual(len(session.head_rows), HEAD_SAMPLES // HEAD_BLOCK)

    def test_pausing_the_head_step_restarts_the_direction(self):
        session = CalibrationSession(1000, 800)
        session.index, now = HEAD_STEP, 10.0
        for _ in range(20):
            now += 1 / 15
            session.collect(self.head_frame(), None, now)
        session.set_paused(True, now)
        session.set_paused(False, now + 60)
        now += 60
        for _ in range(20):  # settle, then less than one direction's time
            now += 1 / 15
            session.collect(self.head_frame(), None, now)
        self.assertEqual(session._direction, 0)
        self.assertIn('to the left', session.progress().message)

    def test_slow_head_drift_is_reported(self):
        session = CalibrationSession(1000, 800)
        for i in range(100):
            features = [0.0] * 4 + [0.0, i * 0.0008] + [1.0, 1.0, 0.3, 0.3]
            session.collect(features, None, 10 + i / 30)
        self.assertIn('keep your head still', session.advice(brightness=120).lower())

    def test_session_advice_measures_frame_rate_and_losses(self):
        session = CalibrationSession(1000, 800)
        for i in range(40):
            session.collect(None if i % 2 else [0.0] * 10, None, 10 + i / 10)
        advice = session.advice(brightness=120)
        self.assertIn('10 fps', advice)
        self.assertIn('eyes were often not found', advice)


class FrameRateControlTests(unittest.TestCase):
    def test_previous_value_is_returned_and_the_new_value_written(self):
        writes = []

        def ioctl(descriptor, request, buffer):
            control, value = struct.unpack('Ii', buffer)
            if request == camera_module.VIDIOC_G_CTRL:
                buffer[:] = struct.pack('Ii', control, 1)
            else:
                writes.append((control, value))

        with (
            patch.object(camera_module.os, 'open', return_value=99),
            patch.object(camera_module.os, 'close') as close,
            patch('fcntl.ioctl', ioctl),
        ):
            previous = camera_module.set_control(
                '/dev/video0', camera_module.EXPOSURE_AUTO_PRIORITY, 0
            )
        self.assertEqual(previous, 1)
        self.assertEqual(writes, [(camera_module.EXPOSURE_AUTO_PRIORITY, 0)])
        close.assert_called_once_with(99)

    def test_unsupported_devices_are_left_alone(self):
        with patch.object(camera_module.os, 'open', side_effect=OSError):
            self.assertIsNone(camera_module.set_control('/dev/video9', 1, 0))

        def unsupported(*_args):
            raise OSError(25, 'Inappropriate ioctl for device')

        with (
            patch.object(camera_module.os, 'open', return_value=7),
            patch.object(camera_module.os, 'close'),
            patch('fcntl.ioctl', unsupported),
        ):
            self.assertIsNone(camera_module.set_control('/dev/video0', 1, 0))


if __name__ == '__main__':
    unittest.main()
