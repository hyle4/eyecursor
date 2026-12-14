import math
import unittest
from dataclasses import replace

from eyecursor.sonar import ActionDispatcher, GazeSample, Rect, SonarEngine, TargetCandidate


def target(identity='a', x=100, revision='1'):
    return TargetCandidate(identity, 'browser', revision, Rect(x, 100, 40, 30), identity)


class SonarTests(unittest.TestCase):
    def setUp(self):
        self.engine = SonarEngine()
        self.targets = [target(), target('b', 170)]
        self.feed(10)

    def feed(self, now, x=120, valid=True, blink=False):
        self.engine.context('browser', self.targets, now)
        self.engine.observe(GazeSample(now, x, 115, valid, blink), now)

    def ready(self):
        self.engine.press(10)
        for now in (10.05, 10.1, 10.15, 10.2):
            self.feed(now)
        self.assertTrue(self.engine.view()['ready'])

    def test_reading_has_no_preview_or_intent(self):
        for tick in range(100):
            self.feed(10 + tick * 0.03, x=120 + tick)
            self.assertFalse(self.engine.view()['active'])
        self.assertIsNone(self.engine.release(13))

    def test_one_release_one_intent(self):
        self.ready()
        self.assertEqual(self.engine.release(10.2).target.identity, 'a')
        self.assertIsNone(self.engine.release(10.21))

    def test_release_before_ready_does_nothing(self):
        self.engine.press(10)
        self.feed(10.05)
        self.assertIsNone(self.engine.release(10.05))

    def test_key_repeat_preserves_original_session(self):
        self.ready()
        number = self.engine.session.number
        self.engine.press(10.2)
        self.assertEqual(number, self.engine.session.number)
        self.assertIsNotNone(self.engine.release(10.2))

    def test_cancelled_hold_cannot_rearm_from_repeat(self):
        self.ready()
        self.engine.cancel('Physical input')
        self.engine.press(10.2)
        self.feed(10.25)
        self.assertIsNone(self.engine.release(10.25))
        self.engine.press(10.25)
        self.feed(10.45)
        self.assertIsNotNone(self.engine.release(10.45))

    def test_blink_never_activates(self):
        self.ready()
        self.feed(10.22, blink=True)
        self.assertIsNone(self.engine.release(10.22))

    def test_blink_requires_fresh_settling_after_reopening(self):
        self.ready()
        self.feed(10.22, blink=True)
        self.feed(10.3)
        self.assertFalse(self.engine.view()['ready'])
        self.feed(10.5)
        self.assertTrue(self.engine.view()['ready'])

    def test_stale_sample_cancels_even_without_new_frames(self):
        self.ready()
        self.assertIsNone(self.engine.release(10.36))
        self.assertTrue(self.engine.session.cancelled)

    def test_invalid_sample_cancels(self):
        self.ready()
        self.feed(10.22, valid=False)
        self.assertIsNone(self.engine.release(10.22))

    def test_nonfinite_sample_rejects(self):
        self.ready()
        self.feed(10.22, x=math.nan)
        self.assertIsNone(self.engine.release(10.22))

    def test_disappearing_or_moved_target_cancels(self):
        for targets in ([], [replace(target(), revision='2')]):
            with self.subTest(targets=targets):
                self.setUp()
                self.ready()
                self.engine.context('browser', targets, 10.22)
                self.assertIsNone(self.engine.release(10.22))

    def test_window_change_cancels(self):
        self.ready()
        self.engine.context('another-window', [], 10.22)
        self.assertIsNone(self.engine.release(10.22))

    def test_unavailable_provider_cancels(self):
        self.ready()
        self.engine.context('browser', self.targets, 10.22, False)
        self.assertIsNone(self.engine.release(10.22))

    def test_expired_target_snapshot_cancels(self):
        self.ready()
        self.engine.observe(GazeSample(10.9, 120, 115, True), 10.9)
        self.assertIsNone(self.engine.release(10.9))

    def test_cycle_requires_no_fine_gaze_movement(self):
        self.ready()
        self.engine.cycle(1, 10.2)
        self.feed(10.25)
        self.assertEqual(self.engine.release(10.25).target.identity, 'b')

    def test_scrolling_release_cannot_activate(self):
        self.ready()
        self.assertTrue(self.engine.scroll(1, 10.2))
        self.assertIsNone(self.engine.release(10.2))

    def test_pause_cancels_and_blocks_press(self):
        self.ready()
        self.engine.pause()
        self.assertIsNone(self.engine.release(10.2))
        self.engine.press(10.2)
        self.assertFalse(self.engine.view()['active'])

    def test_hysteresis_prevents_neighbor_churn(self):
        self.ready()
        self.feed(10.21, x=180)
        self.assertEqual(self.engine.session.selected.identity, 'a')
        self.feed(10.26, x=120)
        self.assertEqual(self.engine.session.selected.identity, 'a')
        self.feed(10.3, x=180)
        self.feed(10.43, x=180)
        self.assertEqual(self.engine.session.selected.identity, 'b')

    def test_old_frame_is_ignored(self):
        self.ready()
        self.engine.observe(GazeSample(9, 180, 115, True), 10.2)
        self.assertEqual(self.engine.sample.x, 120)

    def test_interrupted_neighbor_does_not_inherit_old_settling_time(self):
        self.ready()
        self.feed(10.21, x=180)
        self.feed(10.26, x=120)
        self.feed(10.34, x=180)
        self.assertEqual(self.engine.session.selected.identity, 'a')

    def test_dispatcher_is_disabled_by_default(self):
        self.ready()
        calls = []
        dispatcher = ActionDispatcher(calls.append)
        intent = self.engine.release(10.2)
        self.assertFalse(dispatcher.dispatch(intent))
        dispatcher.enabled = True
        self.assertFalse(dispatcher.dispatch(intent))
        self.assertEqual(calls, [])

    def test_dispatcher_failure_does_not_retry(self):
        self.ready()
        calls = []

        def failed(intent):
            calls.append(intent)
            raise TimeoutError()

        dispatcher = ActionDispatcher(failed, True)
        intent = self.engine.release(10.2)
        with self.assertRaises(TimeoutError):
            dispatcher.dispatch(intent)
        self.assertFalse(dispatcher.dispatch(intent))
        self.assertEqual(len(calls), 1)


if __name__ == '__main__':
    unittest.main()
