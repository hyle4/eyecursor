# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import json
import math
import sys
import tempfile
import time
import unittest
from importlib.metadata import version
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch

try:
    import numpy as np
except ImportError:
    np = None

from eyecursor import tracker as tracker_module
from eyecursor.tracker import (
    ADAPTER_ID,
    FEATURE_COUNT,
    FaceTracker,
    eye_openness,
    iris_features,
    vision_library,
)


class IrisTests(unittest.TestCase):
    def points(self):
        points = [[0.0, 0.0] for _ in range(478)]
        points[33], points[133], points[468] = [10.0, 20.0], [30.0, 20.0], [22.0, 21.0]
        points[263], points[362], points[473] = [50.0, 20.0], [70.0, 20.0], [62.0, 21.0]
        points[159], points[145] = [20.0, 18.0], [20.0, 22.0]
        points[386], points[374] = [60.0, 18.0], [60.0, 22.0]
        return points

    def test_translation_and_scale_do_not_change_gaze_features(self):
        points = self.points()
        shifted = [[2 * x + 30, 2 * y - 20] for x, y in points]
        self.assertEqual(iris_features(points), iris_features(shifted))

    def test_rotation_does_not_change_gaze_features(self):
        points = self.points()
        rotated = [[-y, x] for x, y in points]
        self.assertEqual(iris_features(points), iris_features(rotated))

    def test_invalid_or_missing_eye_data_is_rejected(self):
        self.assertIsNone(iris_features([[0.0, 0.0]] * 10))
        self.assertIsNone(iris_features([[0.0, 0.0]] * 478))

    def test_iris_motion_is_present_even_when_contours_are_stationary(self):
        points = self.points()
        before = iris_features(points)
        points[468] = [24.0, 21.0]
        self.assertNotEqual(before, iris_features(points))

    def test_lid_opening_handles_rotation_and_detects_closed_eyes(self):
        points = self.points()
        rotated = [[-y, x] for x, y in points]
        self.assertEqual(eye_openness(points), eye_openness(rotated))
        points[159] = points[145]
        self.assertEqual(eye_openness(points)[0], 0)


@unittest.skipIf(np is None, 'Numeric tracker packages are available in the managed environment')
class NumericTrackerTests(unittest.TestCase):
    def setUp(self):
        self.tracker = object.__new__(FaceTracker)
        self.tracker.np = np
        self.tracker.model = None
        self.tracker.uncertainty = 80
        self.tracker.gestures = SimpleNamespace(
            starting_head_position=np.zeros((1, 2)), starting_size=np.ones((1, 2))
        )
        rng = np.random.default_rng(4)
        self.features = rng.uniform(0, 1, (150, FEATURE_COUNT))
        self.labels = self.features[:, :2] * [1000, 800]

    def test_reduced_accuracy_is_accepted_and_flagged(self):
        self.tracker.fit(self.features, self.labels)
        quality = self.tracker.validate([(130, 130)] * 80)
        self.assertTrue(quality['reduced_accuracy'])
        self.assertIsNotNone(self.tracker.model)
        self.assertEqual(self.tracker.uncertainty, quality['p95_error_px'])
        self.assertFalse(self.tracker.validate([(10, 10)] * 80)['reduced_accuracy'])

    def calibrate(self, head_terms=True, turning=1.0):
        """Simulated calibration with real eye and head geometry; returns (session, features).

        Gaze is the eyes within the head plus where the head points plus where it is. Per-eye
        iris axes point to the nose. On the grid the head does a fifth of each gaze shift, in
        the head step it turns while the eyes stay on the centre, and in validation it faces
        straight ahead, so the eyes do all the work there.
        """
        from eyecursor.calibration import HEAD_STEP, TRAINING, CalibrationSession
        from eyecursor.filters import PointSmoother

        width, height = 1536, 960
        span = np.array([0.5, 0.32])  # radians of gaze across the screen at about 60 cm
        rng = np.random.default_rng(7)

        def features(x, y, head=(0.0, 0.0, 0.0, 0.0), noise=True):
            gaze = (np.array([x / width, y / height]) - 0.5) * span
            eye = gaze - np.array(head[:2]) - np.array(head[2:])
            openness = 0.19 + 0.12 * eye[1]
            clean = [0.4 * eye[0], 0.3 * eye[1], -0.4 * eye[0], -0.3 * eye[1]]
            clean += [head[2], head[3], 1, 1, openness, openness, *head]
            spread = [0.003] * 4 + [0.001] * 4 + [0.005] * 2 + [0.01] * 2 + [0.001] * 2
            sample = np.asarray(clean, dtype=float)
            return sample + rng.normal(0, spread) if noise else sample

        session = CalibrationSession(
            width, height, smoother=PointSmoother(4.0, 0.5, width, height, asymmetric=False)
        )
        now, previous, index, started = 0.0, session.point, 0, 0.0
        target = session.point
        while not session.complete:
            now += 1 / 15
            if session.index != index:
                previous, index, started = target, session.index, now
            target = session.point
            gaze = previous if now - started < 0.25 else target
            angle = (np.array([gaze[0] / width, gaze[1] / height]) - 0.5) * span
            if session.index < HEAD_STEP:
                head = (0.2 * angle[0], 0.2 * angle[1], 0.0, 0.0)
            elif session.index == HEAD_STEP:
                head = (0.08 * math.sin(now * 2.5), 0.06 * math.sin(now * 1.9), 0.0, 0.0)
                head = tuple(turning * value for value in head)
            else:
                head = (0.0, 0.0, 0.0, 0.0)
            sample = features(*gaze, head=head)
            prediction = self.tracker.predict(sample)
            if session.collect(sample, prediction, now) == 'fit':
                if not head_terms:
                    for row in session.features:
                        row[10:] = 0.0
                self.tracker.fit(session.features, session.labels)
        self.assertEqual(session.index, TRAINING + 4)
        return session, features

    def test_calibration_learns_how_the_head_moves_the_gaze(self):
        from eyecursor.calibration import CHECK_POINTS

        session, features = self.calibrate()
        quality = self.tracker.validate(session.errors)
        self.assertLess(quality['p95_error_px'], 100)
        coef = self.tracker.model.coef
        self.assertTrue(np.all(coef[:, 4:8] == 0))
        self.assertEqual(coef[0, 10], coef[0, 12])  # yaw and position share one coefficient
        self.assertEqual(coef[1, 11], coef[1, 13])
        self.assertGreater(coef[0, 10], 0)
        self.assertGreater(coef[1, 11], 0)
        # Turning moves horizontal gaze only; nodding vertical gaze only.
        self.assertTrue(np.all(coef[0, [11, 13]] == 0) and np.all(coef[1, [10, 12]] == 0))
        for x, y in CHECK_POINTS:
            point = np.array([x * 1536, y * 960])
            for head in ((0, 0, 0, 0), (0.1, 0, 0, 0), (0, -0.08, 0, 0), (0.05, 0.05, 0.02, 0)):
                with self.subTest(point=point.tolist(), head=head):
                    predicted = self.tracker.predict(features(*point, head=head, noise=False))
                    self.assertLess(np.linalg.norm(predicted - point), 60)

    def test_a_head_that_barely_turned_gives_no_head_terms(self):
        """Pose noise alone must not become a coefficient (a real session failed that way)."""
        self.calibrate(turning=0.05)
        coef = self.tracker.model.coef
        self.assertTrue(np.all(coef[:, 10:] == 0))
        self.assertTrue(np.any(coef[:, :4] != 0))

    def test_implausible_head_gain_is_dropped(self):
        rng = np.random.default_rng(2)
        data = rng.normal(0, 0.01, (60, FEATURE_COUNT))
        data[:, 10] = rng.normal(0, 0.05, 60)  # head turns a lot
        labels = np.column_stack([data[:, 0] * 1e4 - data[:, 10] * 3000, data[:, 1] * 1e4])
        self.tracker.fit(data, labels)  # gain of the wrong sign: not physical
        self.assertTrue(np.all(self.tracker.model.coef[:, 10:] == 0))
        labels[:, 0] = data[:, 0] * 1e4 + data[:, 10] * 3000
        self.tracker.fit(data, labels)
        self.assertAlmostEqual(self.tracker.model.coef[0, 10] / 0.05, 3000, delta=300)

    def test_fit_refuses_malformed_rows(self):
        with self.assertRaises(ValueError):
            self.tracker.fit(np.zeros((5, 3)), np.zeros((5, 2)))
        with self.assertRaises(ValueError):
            self.tracker.fit(np.zeros((5, FEATURE_COUNT)), np.zeros((4, 2)))

    def test_without_head_terms_the_same_calibration_fails(self):
        """Guards the test above: eyes alone overshoot when the head stops helping."""
        session, _ = self.calibrate(head_terms=False)
        self.assertGreater(np.percentile(np.linalg.norm(session.errors, axis=1), 95), 100)

    def test_fit_and_numeric_profile_roundtrip(self):
        self.tracker.fit(self.features, self.labels)
        sample = np.array([0.2, 0.4] + [0.5] * (FEATURE_COUNT - 2))
        expected = self.tracker.predict(sample)
        quality = self.tracker.validate([(10, 10)] * 80)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'profile.json'
            self.tracker.save(path, {'camera': 0}, quality)
            restored = object.__new__(FaceTracker)
            restored.np = np
            restored.model = None
            restored.gestures = SimpleNamespace()
            self.assertTrue(restored.load(path, {'camera': 0}))
            np.testing.assert_allclose(restored.predict(sample), expected)
            self.assertFalse(restored.load(path, {'camera': 1}))

    def test_bad_quality_never_arms_a_model(self):
        self.tracker.fit(self.features, self.labels)
        with self.assertRaises(ValueError):
            self.tracker.validate([(200, 200)] * 80)
        self.assertIsNone(self.tracker.model)

    def test_incomplete_validation_is_rejected(self):
        with self.assertRaises(ValueError):
            self.tracker.validate([(1, 1)] * 30)

    def test_corrupt_or_nonfinite_profile_is_rejected(self):
        self.tracker.fit(self.features, self.labels)
        quality = self.tracker.validate([(10, 10)] * 80)
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'profile.json'
            self.tracker.save(path, {'camera': 0}, quality)
            data = json.loads(path.read_text())
            data['scale'][0] = 0
            path.write_text(json.dumps(data))
            self.assertFalse(self.tracker.load(path, {'camera': 0}))
            data['scale'][0] = float('nan')
            path.write_text(json.dumps(data))
            self.assertFalse(self.tracker.load(path, {'camera': 0}))

    def saved_profile(self, directory, identity=None):
        identity = identity or {'camera': 0}
        self.tracker.fit(self.features, self.labels)
        path = Path(directory) / 'abcdef012345abcdef012345.json'
        self.tracker.save(path, identity, self.tracker.validate([(10, 10)] * 80))
        return path, identity

    def reloaded(self, path, identity, now=None):
        restored = object.__new__(FaceTracker)
        restored.np = np
        restored.model = None
        restored.gestures = SimpleNamespace()
        return restored, restored.load(path, identity, now)

    def edit(self, path, **changes):
        data = json.loads(path.read_text())
        data.update(changes)
        path.write_text(json.dumps(data))

    def test_adapter_id_names_the_mediapipe_version(self):
        self.assertIn(version('mediapipe'), ADAPTER_ID)
        self.assertNotEqual(ADAPTER_ID, 'eyegestures-3.2.4-iris-v3')

    def test_profile_from_an_older_mediapipe_is_invalidated_and_set_aside(self):
        with tempfile.TemporaryDirectory() as directory:
            path, identity = self.saved_profile(directory)
            self.edit(path, adapter='eyegestures-3.2.4-iris-v3')
            restored, loaded = self.reloaded(path, identity)
            self.assertFalse(loaded)
            self.assertIsNone(restored.model)
            self.assertIn('calibrate again', restored.profile_problem)
            self.assertFalse(path.exists())
            self.assertTrue(path.with_suffix('.invalid').exists())

    def test_missing_profile_is_normal_and_silent(self):
        with tempfile.TemporaryDirectory() as directory:
            restored, loaded = self.reloaded(Path(directory) / 'none.json', {'camera': 0})
            self.assertFalse(loaded)
            self.assertIsNone(restored.profile_problem)
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_unusable_profiles_are_quarantined_once_not_retried_every_start(self):
        bad_documents = ('{not json', '[1, 2]', '7', 'null', '[' * 20000, '{"version": 1}')
        for text in bad_documents:
            with self.subTest(text=text[:20]), tempfile.TemporaryDirectory() as directory:
                path = Path(directory) / 'p.json'
                path.write_text(text)
                restored, loaded = self.reloaded(path, {'camera': 0})
                self.assertFalse(loaded)
                self.assertIn('calibrate again', restored.profile_problem)
                self.assertFalse(path.exists())
                self.assertTrue(path.with_suffix('.invalid').exists())
                # The next start finds nothing and stays quiet.
                again, loaded = self.reloaded(path, {'camera': 0})
                self.assertFalse(loaded)
                self.assertIsNone(again.profile_problem)

    def test_profile_for_another_device_or_display_is_rejected(self):
        with tempfile.TemporaryDirectory() as directory:
            path, _ = self.saved_profile(directory, {'camera': 0, 'device': 'by-id:a'})
            restored, loaded = self.reloaded(path, {'camera': 0, 'device': 'by-id:b'})
            self.assertFalse(loaded)
            self.assertIn('different camera or display', restored.profile_problem)
            self.assertFalse(path.exists())

    def test_expired_profile_is_deleted_not_kept(self):
        with tempfile.TemporaryDirectory() as directory:
            path, identity = self.saved_profile(directory)
            restored, loaded = self.reloaded(path, identity, now=time.time() + 8 * 86400)
            self.assertFalse(loaded)
            self.assertIn('expired', restored.profile_problem)
            self.assertEqual(list(Path(directory).iterdir()), [])

    def test_profile_created_in_the_future_is_rejected_but_small_skew_is_allowed(self):
        with tempfile.TemporaryDirectory() as directory:
            path, identity = self.saved_profile(directory)
            self.edit(path, created=time.time() + 120)
            self.assertTrue(self.reloaded(path, identity)[1])
            self.edit(path, created=time.time() + 3600)
            restored, loaded = self.reloaded(path, identity)
            self.assertFalse(loaded)
            self.assertIsNone(restored.model)
            self.assertTrue(path.with_suffix('.invalid').exists())

    def test_non_numeric_or_nonfinite_creation_time_is_rejected(self):
        for created in ('now', None, True, float('nan'), float('inf')):
            with self.subTest(created=created), tempfile.TemporaryDirectory() as directory:
                path, identity = self.saved_profile(directory)
                self.edit(path, created=created)
                self.assertFalse(self.reloaded(path, identity)[1])

    def test_rejected_profile_leaves_no_partial_state(self):
        with tempfile.TemporaryDirectory() as directory:
            path, identity = self.saved_profile(directory)
            self.edit(path, head_size=[[0.0, 1.0]])
            restored = object.__new__(FaceTracker)
            restored.np = np
            restored.gestures = SimpleNamespace(starting_size='unchanged')
            self.assertFalse(restored.load(path, identity))
            self.assertIsNone(restored.model)
            self.assertEqual(restored.gestures.starting_size, 'unchanged')

    def test_saving_without_a_model_is_a_value_error(self):
        with tempfile.TemporaryDirectory() as directory, self.assertRaises(ValueError):
            self.tracker.save(Path(directory) / 'p.json', {}, {})

    def test_features_reject_invalid_landmarks(self):
        self.tracker.gestures.getLandmarks = lambda _: (np.array([[float('nan'), 1]]), False, None)
        self.assertEqual(self.tracker.features(None), (None, False))


def fake_gestures():
    return SimpleNamespace(finder=SimpleNamespace(mp_face_mesh=Mock()))


class ResetAndCloseTests(unittest.TestCase):
    def make(self):
        tracker = object.__new__(FaceTracker)
        tracker.gestures = fake_gestures()
        tracker.model = object()
        return tracker

    def test_close_is_idempotent(self):
        tracker = self.make()
        mesh = tracker.gestures.finder.mp_face_mesh
        tracker.close()
        tracker.close()
        mesh.close.assert_called_once()

    def test_failed_reset_keeps_a_consistent_tracker_and_closes_once(self):
        tracker = self.make()
        old, model = tracker.gestures, tracker.model
        with (
            patch.object(tracker_module, '_build_gestures', side_effect=RuntimeError('boom')),
            self.assertRaisesRegex(RuntimeError, 'boom'),
        ):
            tracker.reset()
        self.assertIs(tracker.gestures, old)
        self.assertIs(tracker.model, model)
        old.finder.mp_face_mesh.close.assert_not_called()
        tracker.close()
        tracker.close()
        old.finder.mp_face_mesh.close.assert_called_once()

    def test_successful_reset_closes_the_old_graph_once_and_adopts_the_new_one(self):
        tracker = self.make()
        old, fresh = tracker.gestures, fake_gestures()
        with patch.object(tracker_module, '_build_gestures', return_value=fresh):
            tracker.reset()
        self.assertIs(tracker.gestures, fresh)
        self.assertIsNone(tracker.model)
        old.finder.mp_face_mesh.close.assert_called_once()
        tracker.close()
        tracker.close()
        fresh.finder.mp_face_mesh.close.assert_called_once()

    def test_reset_after_close_does_not_close_the_old_graph_again(self):
        tracker = self.make()
        old, fresh = tracker.gestures, fake_gestures()
        tracker.close()
        with patch.object(tracker_module, '_build_gestures', return_value=fresh):
            tracker.reset()
        old.finder.mp_face_mesh.close.assert_called_once()
        tracker.close()
        fresh.finder.mp_face_mesh.close.assert_called_once()

    def test_failed_finder_swap_closes_the_half_built_graph(self):
        gestures = fake_gestures()
        library = Mock(return_value=gestures)
        with (
            patch.object(tracker_module, 'vision_library', return_value=library),
            patch.object(tracker_module, '_use_rgb_finder', side_effect=RuntimeError('no finder')),
            self.assertRaisesRegex(RuntimeError, 'no finder'),
        ):
            tracker_module._build_gestures()
        gestures.finder.mp_face_mesh.close.assert_called_once()


@unittest.skipIf(np is None, 'Numeric packages unavailable')
class FreshFaceFeaturesTests(unittest.TestCase):
    def setUp(self):
        self.points = IrisTests().points()
        self.mesh = SimpleNamespace(
            landmark=[SimpleNamespace(x=x / 100, y=y / 100, z=0.0) for x, y in self.points]
        )
        self.result = SimpleNamespace(multi_face_landmarks=[self.mesh])
        self.tracker = object.__new__(FaceTracker)
        self.tracker.np = np
        self.tracker.gestures = SimpleNamespace(
            finder=SimpleNamespace(find=Mock(return_value=self.result)),
            face=SimpleNamespace(landmarks=None),
            starting_size=np.zeros((1, 2)),
            starting_head_position=np.zeros((1, 2)),
        )
        self.tracker.head_pose = Mock()
        self.tracker.head_pose.update.return_value = (0.1, -0.2, 0.01, 0.02)
        self.frame = np.full((100, 100, 3), [5, 10, 20], dtype='uint8')

    def test_rgb_is_converted_once_and_iris_height_is_preserved(self):
        features, blink = self.tracker.features(self.frame)
        self.assertFalse(blink)
        self.assertEqual(features.shape, (FEATURE_COUNT,))
        np.testing.assert_allclose(features[10:], [0.1, -0.2, 0.01, 0.02])
        points, width, height = self.tracker.head_pose.update.call_args.args
        self.assertEqual((points.shape, width, height), ((478, 3), 100, 100))
        rgb = self.tracker.gestures.finder.find.call_args.args[0]
        np.testing.assert_array_equal(rgb[0, 0], [20, 10, 5])
        self.assertAlmostEqual(features[1], 0.05)
        self.mesh.landmark[468].y = 0.22
        moved, _ = self.tracker.features(self.frame)
        self.assertAlmostEqual(moved[1], 0.10)
        self.assertAlmostEqual(self.tracker.gestures.face.landmarks[468, 1], 22)

    def test_missing_face_clears_previous_landmarks(self):
        self.assertIsNotNone(self.tracker.features(self.frame)[0])
        self.tracker.gestures.finder.find.return_value = SimpleNamespace(multi_face_landmarks=None)
        self.assertEqual(self.tracker.features(self.frame), (None, False))
        self.assertIsNone(self.tracker.gestures.face.landmarks)

    def test_no_features_until_the_head_pose_is_known(self):
        self.tracker.head_pose.update.return_value = None
        self.assertEqual(self.tracker.features(self.frame), (None, False))

    def test_head_scales_are_not_transformed_as_contour_points(self):
        features, _ = self.tracker.features(self.frame)
        np.testing.assert_allclose(features[4:8], [0, 0, 1, 1])


@unittest.skipIf(sys.version_info[:2] != (3, 12), 'Run the real SDK check in managed Python 3.12')
class VisionAdapterTests(unittest.TestCase):
    def test_blank_frame_does_not_reuse_face_and_reset_releases_graph(self):
        previous = sys.modules.get('sounddevice')
        library = vision_library()
        self.assertEqual(library.__name__, 'EyeGestures_v3')
        self.assertIs(sys.modules.get('sounddevice'), previous)
        tracker = FaceTracker()
        try:
            features, blink = tracker.features(tracker.np.zeros((480, 640, 3), dtype='uint8'))
            self.assertIsNone(features)
            self.assertFalse(blink)
            tracker.reset()
        finally:
            tracker.close()


if __name__ == '__main__':
    unittest.main()
