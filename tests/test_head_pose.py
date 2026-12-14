# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import math
import unittest

try:
    import cv2  # noqa: F401
    import numpy as np
except ImportError:  # pragma: no cover - the managed environment has both
    np = None

from eyecursor.head_pose import INTERIOR, PAIRS, REFERENCE_FRAMES, HeadPose

WIDTH, HEIGHT = 1280, 720


def face_shape():
    """A face-like rigid surface in millimetres: x right, y down, z into the head."""
    rng = np.random.default_rng(3)
    shape = np.zeros((478, 3))
    shape[:, 0] = rng.uniform(-70, 70, 478)
    shape[:, 1] = rng.uniform(-90, 90, 478)
    # The middle of the face (the nose) sits nearest the camera.
    shape[:, 2] = 40 - 40 * np.exp(-(shape[:, 0] ** 2 + shape[:, 1] ** 2) / 4000)
    for right, left in PAIRS:
        shape[right, 0] = -abs(shape[left, 0]) - 10
        shape[left] = shape[right] * [-1, 1, 1]
    return shape


def seen(shape, yaw=0.0, pitch=0.0, position=(0.0, 0.0, 600.0)):
    """Landmarks as the face mesh reports them: pixels, plus relative depth in pixels."""
    # Rotations chosen so the face points toward +x for positive yaw and down for pitch.
    turn = np.array(
        [[math.cos(-yaw), 0, math.sin(-yaw)], [0, 1, 0], [-math.sin(-yaw), 0, math.cos(-yaw)]]
    )
    nod = np.array(
        [[1, 0, 0], [0, math.cos(pitch), -math.sin(pitch)], [0, math.sin(pitch), math.cos(pitch)]]
    )
    camera = shape @ (nod @ turn).T + np.asarray(position)
    focal, depth = WIDTH, float(position[2])
    return np.column_stack(
        [
            focal * camera[:, 0] / camera[:, 2] + WIDTH / 2,
            focal * camera[:, 1] / camera[:, 2] + HEIGHT / 2,
            (camera[:, 2] - depth) * focal / depth,
        ]
    )


@unittest.skipIf(np is None, 'Numeric packages unavailable')
class HeadPoseTests(unittest.TestCase):
    def setUp(self):
        self.shape = face_shape()
        self.pose = HeadPose()
        for _ in range(REFERENCE_FRAMES - 1):
            self.assertIsNone(self.pose.update(seen(self.shape), WIDTH, HEIGHT))
        self.assertIsNone(self.pose.update(seen(self.shape), WIDTH, HEIGHT))
        self.assertEqual(self.pose.reference.shape, (len(INTERIOR), 3))
        # Where the face plane points is a constant offset, which the gaze model absorbs.
        self.start = np.asarray(self.pose.update(seen(self.shape), WIDTH, HEIGHT))
        self.assertTrue(np.all(np.abs(self.start) < 0.03))

    def change(self, **view):
        return np.asarray(self.pose.update(seen(self.shape, **view), WIDTH, HEIGHT)) - self.start

    def test_rotation_is_recovered(self):
        for yaw, pitch in ((0.1, 0.0), (0.0, 0.1), (-0.15, 0.08), (0.2, -0.12)):
            with self.subTest(yaw=yaw, pitch=pitch):
                found = self.change(yaw=yaw, pitch=pitch)
                self.assertAlmostEqual(found[0], yaw, delta=0.005)
                self.assertAlmostEqual(found[1], pitch, delta=0.005)

    def test_position_is_the_direction_from_the_camera(self):
        found = self.change(position=(60, -30, 600))
        self.assertAlmostEqual(found[0], 0.0, delta=0.005)  # moving is not turning
        self.assertAlmostEqual(found[1], 0.0, delta=0.005)
        self.assertAlmostEqual(found[2], math.atan(60 / 600), delta=0.005)
        self.assertAlmostEqual(found[3], math.atan(-30 / 600), delta=0.005)

    def test_unusable_input_gives_none(self):
        self.assertIsNone(self.pose.update(np.zeros((10, 3)), WIDTH, HEIGHT))
        bad = seen(self.shape)
        bad[5, 0] = math.nan
        self.assertIsNone(self.pose.update(bad, WIDTH, HEIGHT))
        self.assertIsNone(self.pose.update(seen(self.shape), 0, HEIGHT))
        self.assertIsNone(self.pose.update(np.zeros((478, 3)), WIDTH, HEIGHT))
        self.assertIsNotNone(self.pose.update(seen(self.shape, 0.05), WIDTH, HEIGHT))

    def test_reset_builds_a_new_reference(self):
        self.pose.reset()
        self.assertIsNone(self.pose.reference)
        self.assertIsNone(self.pose.update(seen(self.shape), WIDTH, HEIGHT))

    def test_reference_waits_for_a_steady_head(self):
        pose = HeadPose()
        for index in range(3 * REFERENCE_FRAMES):
            view = seen(self.shape, yaw=0.15 * (-1) ** index)  # shaking the head
            self.assertIsNone(pose.update(view, WIDTH, HEIGHT))
        self.assertIsNone(pose.reference)
        for _ in range(REFERENCE_FRAMES):
            pose.update(seen(self.shape), WIDTH, HEIGHT)
        self.assertIsNotNone(pose.reference)
        found = np.asarray(pose.update(seen(self.shape, yaw=0.1), WIDTH, HEIGHT)) - self.start
        self.assertAlmostEqual(found[0], 0.1, delta=0.005)

    def test_a_flat_reference_is_refused(self):
        pose = HeadPose()
        for _ in range(REFERENCE_FRAMES):
            self.assertIsNone(pose.update(np.zeros((478, 3)), WIDTH, HEIGHT))
        self.assertIsNone(pose.reference)


if __name__ == '__main__':
    unittest.main()
