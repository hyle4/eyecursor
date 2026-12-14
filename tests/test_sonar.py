# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import json
import math
import tempfile
import unittest
from dataclasses import replace
from pathlib import Path
from unittest import mock

from eyecursor.metrics import Metrics
from eyecursor.sonar import (
    ActionDispatcher,
    ActionIntent,
    GazeSample,
    InteractionSession,
    Rect,
    SonarEngine,
    TargetCandidate,
)


def target(identity='a', x=100, revision='1'):
    return TargetCandidate(identity, 'browser', revision, Rect(x, 100, 40, 30), identity)


class SonarTests(unittest.TestCase):
    def setUp(self) -> None:
        self.engine = SonarEngine()
        self.targets = [target(), target('b', 170)]
        self.feed(10)

    @property
    def session(self) -> InteractionSession:
        assert self.engine.session is not None
        return self.engine.session

    @property
    def selected_identity(self) -> str:
        assert self.session.selected is not None
        return self.session.selected.identity

    def released(self, now: float) -> ActionIntent:
        intent = self.engine.release(now)
        assert intent is not None
        return intent

    def feed(self, now, x=120, valid=True, blink=False):
        self.engine.context('browser', self.targets, now)
        self.engine.observe(GazeSample(now, x, 115, valid, blink), now)

    def ready(self) -> None:
        self.engine.press(10)
        for now in (10.05, 10.1, 10.15, 10.2):
            self.feed(now)
        self.assertTrue(self.engine.view()['ready'])

    def test_reading_has_no_preview_or_intent(self) -> None:
        for tick in range(100):
            self.feed(10 + tick * 0.03, x=120 + tick)
            self.assertFalse(self.engine.view()['active'])
        self.assertIsNone(self.engine.release(13))

    def test_one_release_one_intent(self) -> None:
        self.ready()
        self.assertEqual(self.released(10.2).target.identity, 'a')
        self.assertIsNone(self.engine.release(10.21))

    def test_release_before_ready_does_nothing(self) -> None:
        self.engine.press(10)
        self.feed(10.05)
        self.assertIsNone(self.engine.release(10.05))

    def test_key_repeat_preserves_original_session(self) -> None:
        self.ready()
        number = self.session.number
        self.engine.press(10.2)
        self.assertEqual(number, self.session.number)
        self.assertIsNotNone(self.engine.release(10.2))

    def test_cancelled_hold_cannot_rearm_from_repeat(self) -> None:
        self.ready()
        self.engine.cancel('Physical input')
        self.engine.press(10.2)
        self.feed(10.25)
        self.assertIsNone(self.engine.release(10.25))
        self.engine.press(10.25)
        self.feed(10.45)
        self.assertIsNotNone(self.engine.release(10.45))

    def test_blink_never_activates(self) -> None:
        self.ready()
        self.feed(10.22, blink=True)
        self.assertIsNone(self.engine.release(10.22))

    def test_blink_requires_fresh_settling_after_reopening(self) -> None:
        self.ready()
        self.feed(10.22, blink=True)
        self.feed(10.3)
        self.assertFalse(self.engine.view()['ready'])
        self.feed(10.5)
        self.assertTrue(self.engine.view()['ready'])

    def test_stale_sample_cancels_even_without_new_frames(self) -> None:
        self.ready()
        self.assertIsNone(self.engine.release(10.36))
        self.assertTrue(self.session.cancelled)

    def test_invalid_sample_cancels(self) -> None:
        self.ready()
        self.feed(10.22, valid=False)
        self.assertIsNone(self.engine.release(10.22))

    def test_nonfinite_sample_rejects(self) -> None:
        self.ready()
        self.feed(10.22, x=math.nan)
        self.assertIsNone(self.engine.release(10.22))

    def test_disappearing_or_moved_target_cancels(self) -> None:
        for targets in ([], [replace(target(), revision='2')]):
            with self.subTest(targets=targets):
                self.setUp()
                self.ready()
                self.engine.context('browser', targets, 10.22)
                self.assertIsNone(self.engine.release(10.22))

    def test_window_change_cancels(self) -> None:
        self.ready()
        self.engine.context('another-window', [], 10.22)
        self.assertIsNone(self.engine.release(10.22))

    def test_unavailable_provider_cancels(self) -> None:
        self.ready()
        self.engine.context('browser', self.targets, 10.22, False)
        self.assertIsNone(self.engine.release(10.22))

    def test_expired_target_snapshot_cancels(self) -> None:
        self.ready()
        self.engine.observe(GazeSample(10.9, 120, 115, True), 10.9)
        self.assertIsNone(self.engine.release(10.9))

    def test_cycle_requires_no_fine_gaze_movement(self) -> None:
        self.ready()
        self.engine.cycle(1, 10.2)
        self.feed(10.25)
        self.assertEqual(self.released(10.25).target.identity, 'b')

    def test_scrolling_release_cannot_activate(self) -> None:
        self.ready()
        self.assertTrue(self.engine.scroll(1, 10.2))
        self.assertIsNone(self.engine.release(10.2))

    def test_pause_cancels_and_blocks_press(self) -> None:
        self.ready()
        self.engine.pause()
        self.assertIsNone(self.engine.release(10.2))
        self.engine.press(10.2)
        self.assertFalse(self.engine.view()['active'])

    def test_hysteresis_prevents_neighbor_churn(self) -> None:
        self.ready()
        self.feed(10.21, x=180)
        self.assertEqual(self.selected_identity, 'a')
        self.feed(10.26, x=120)
        self.assertEqual(self.selected_identity, 'a')
        self.feed(10.3, x=180)
        self.feed(10.43, x=180)
        self.assertEqual(self.selected_identity, 'b')

    def test_release_after_gaze_left_armed_target_during_hysteresis_does_not_activate(self) -> None:
        self.ready()
        self.feed(10.21, x=260)  # Within reach of b only: a is more than the radius away.
        self.assertFalse(self.engine.view()['ready'])
        self.assertEqual(self.session.reason, 'Settling on target')
        self.assertIsNone(self.engine.release(10.22))

    def test_armed_target_stays_armed_while_still_within_reach(self) -> None:
        self.ready()
        self.feed(10.21, x=180)  # b is nearer, but a is still within the acquisition radius.
        self.assertTrue(self.engine.view()['ready'])
        self.assertEqual(self.released(10.22).target.identity, 'a')

    def test_gaze_that_left_armed_target_must_settle_before_rearming(self) -> None:
        self.ready()
        self.feed(10.21, x=260)
        self.feed(10.3, x=260)
        self.assertFalse(self.engine.view()['ready'])
        self.feed(10.5, x=260)
        self.assertTrue(self.engine.view()['ready'])
        self.assertEqual(self.released(10.5).target.identity, 'b')

    def test_old_frame_is_ignored(self) -> None:
        self.ready()
        self.engine.observe(GazeSample(9, 180, 115, True), 10.2)
        self.assertEqual(self.engine.sample.x, 120)

    def test_interrupted_neighbor_does_not_inherit_old_settling_time(self) -> None:
        self.ready()
        self.feed(10.21, x=180)
        self.feed(10.26, x=120)
        self.feed(10.34, x=180)
        self.assertEqual(self.selected_identity, 'a')

    def test_dispatcher_is_disabled_by_default(self) -> None:
        self.ready()
        calls: list[ActionIntent] = []
        dispatcher = ActionDispatcher(calls.append)
        intent = self.engine.release(10.2)
        self.assertFalse(dispatcher.dispatch(intent))
        dispatcher.enabled = True
        self.assertFalse(dispatcher.dispatch(intent))
        self.assertEqual(calls, [])

    def test_dispatcher_failure_does_not_retry(self) -> None:
        self.ready()
        calls: list[ActionIntent] = []

        def failed(intent):
            calls.append(intent)
            raise TimeoutError()

        dispatcher = ActionDispatcher(failed, True)
        intent = self.engine.release(10.2)
        with self.assertRaises(TimeoutError):
            dispatcher.dispatch(intent)
        self.assertFalse(dispatcher.dispatch(intent))
        self.assertEqual(len(calls), 1)


class MetricsTests(unittest.TestCase):
    def test_percentile_is_nearest_rank(self) -> None:
        self.assertIsNone(Metrics.percentile([]))
        self.assertEqual(Metrics.percentile([7]), 7)
        self.assertEqual(Metrics.percentile([1, 2]), 2)  # Floor indexing gave 1.
        self.assertEqual(Metrics.percentile(range(1, 21)), 19)
        self.assertEqual(Metrics.percentile(range(1, 101)), 95)
        self.assertEqual(Metrics.percentile([5, 1, 3], 0.5), 3)
        self.assertEqual(Metrics.percentile([5, 1, 3], 0), 1)
        self.assertEqual(Metrics.percentile([5, 1, 3], 1), 5)

    def test_save_is_atomic_and_leaves_no_temporary_files(self) -> None:
        metrics = Metrics()
        metrics.counts['successful_actions'] += 1
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'nested' / 'metrics.json'
            metrics.save(path)
            self.assertEqual(json.loads(path.read_text())['counts'], {'successful_actions': 1})
            before = path.read_text()
            with (
                mock.patch('os.replace', side_effect=OSError('disk full')),
                self.assertRaises(OSError),
            ):
                metrics.save(path)
            self.assertEqual(path.read_text(), before)
            self.assertEqual([p.name for p in path.parent.iterdir()], ['metrics.json'])


class TargetParsingTests(unittest.TestCase):
    def candidate(self, **bounds: object) -> dict[str, object]:
        box: dict[str, object] = {'x': 1, 'y': 2, 'width': 30, 'height': 40}
        box.update(bounds)
        return {'identity': 'a', 'window': 'w', 'revision': '1', 'bounds': box}

    def test_valid_bounds_become_floats(self) -> None:
        target = TargetCandidate.from_dict(self.candidate())
        self.assertEqual(target.bounds, Rect(1.0, 2.0, 30.0, 40.0))

    def test_malformed_bounds_are_value_errors(self) -> None:
        bad: list[dict[str, object]] = [
            self.candidate(x=True),
            self.candidate(width=10**400),
            self.candidate(height='40'),
            self.candidate(width=0),
            self.candidate(y=float('nan')),
            self.candidate(extra=1),
            {'identity': 'a', 'window': 'w', 'revision': '1', 'bounds': [1, 2, 3, 4]},
        ]
        for value in bad:
            with self.subTest(value=value), self.assertRaises(ValueError):
                TargetCandidate.from_dict(value)


if __name__ == '__main__':
    unittest.main()
