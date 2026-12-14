import json
import sys
import tempfile
import unittest
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

try:
    import numpy as np
except ImportError:
    np = None

from eyecursor.tracker import FaceTracker, eye_openness, iris_features, vision_library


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
        self.features = rng.uniform(0, 1, (150, 10))
        self.labels = self.features[:, :2] * [1000, 800]

    def test_fit_and_numeric_profile_roundtrip(self):
        self.tracker.fit(self.features, self.labels)
        sample = np.array([0.2, 0.4] + [0.5] * 8)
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

    def test_features_reject_invalid_landmarks(self):
        self.tracker.gestures.getLandmarks = lambda _: (np.array([[float('nan'), 1]]), False, None)
        self.assertEqual(self.tracker.features(None), (None, False))


@unittest.skipIf(np is None, 'Numeric packages unavailable')
class FreshFaceFeaturesTests(unittest.TestCase):
    def setUp(self):
        self.points = IrisTests().points()
        self.mesh = SimpleNamespace(
            landmark=[SimpleNamespace(x=x / 100, y=y / 100) for x, y in self.points]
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
        self.frame = np.full((100, 100, 3), [5, 10, 20], dtype='uint8')

    def test_rgb_is_converted_once_and_iris_height_is_preserved(self):
        features, blink = self.tracker.features(self.frame)
        self.assertFalse(blink)
        self.assertEqual(features.shape, (10,))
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
