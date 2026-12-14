# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import unittest

import numpy as np

from eyecursor.camera_check import CameraHealth, camera_message


class CameraCheckTests(unittest.TestCase):
    def test_dark_feed_does_not_claim_a_shutter_or_face_problem(self):
        message = camera_message(2.8, False)
        self.assertIn('too dark', message)
        self.assertNotIn('shutter', message)
        self.assertNotIn('Face not visible', message)

    def test_missing_face_and_blink_have_different_messages(self):
        self.assertIn('face not detected yet', camera_message(100, False))
        self.assertIn('blink normally', camera_message(100, True, True))
        self.assertIn('ready to calibrate', camera_message(100, True))

    def test_camera_health_never_contains_image_or_landmark_data(self):
        result = CameraHealth().observe(np.zeros((480, 640, 3), dtype='uint8'), None)
        self.assertEqual(
            set(result),
            {'message', 'state', 'brightness', 'contrast', 'blank_seconds', 'face_visible'},
        )
        self.assertTrue(
            all(isinstance(value, (str, float, int, bool)) for value in result.values())
        )
        self.assertFalse(result['face_visible'])

    def test_blank_feed_requires_sustained_low_detail_after_warmup(self):
        health = CameraHealth()
        frame = np.full((90, 160, 3), 18, dtype='uint8')
        self.assertEqual(health.observe(frame, None, now=10)['state'], 'low_light')
        self.assertEqual(health.observe(frame, None, now=11.9)['state'], 'low_light')
        result = health.observe(frame, None, now=12)
        self.assertEqual(result['state'], 'blank')
        self.assertIn('image stays blank', result['message'])
        self.assertNotIn('shutter', result['message'])

    def test_dark_but_detailed_image_is_not_a_blank_feed(self):
        health = CameraHealth()
        frame = np.zeros((90, 160, 3), dtype='uint8')
        frame[:, :80] = 30
        health.observe(frame, None, now=10)
        self.assertEqual(health.observe(frame, None, now=15)['state'], 'low_light')

    def test_recovery_resets_blank_history_and_keeps_face_readiness(self):
        health = CameraHealth()
        frame = np.full((90, 160, 3), 18, dtype='uint8')
        health.observe(frame, None, now=10)
        self.assertEqual(health.observe(frame, None, now=12)['state'], 'blank')
        self.assertEqual(health.observe(frame, [1], now=13)['state'], 'ready')
        self.assertEqual(health.observe(frame, [1], blink=True, now=14)['state'], 'blink')
        self.assertEqual(health.observe(frame, None, now=15)['state'], 'low_light')

    def test_missing_frames_break_the_blank_observation_period(self):
        health = CameraHealth()
        frame = np.zeros((90, 160, 3), dtype='uint8')
        health.observe(frame, None, now=10)
        health.reset()
        self.assertEqual(health.observe(frame, None, now=20)['state'], 'low_light')
