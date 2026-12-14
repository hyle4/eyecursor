# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import contextlib
import io
import json
import math
import os
import tempfile
import threading
import time
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any, ClassVar
from unittest.mock import patch

import numpy as np

from eyecursor import tracking_worker
from eyecursor.calibration import CalibrationProgress, profile_path
from eyecursor.tracking_worker import CommandInbox, ProtocolError, main, read_commands

GEOMETRY = {'name': 'T', 'width': 1000, 'height': 800, 'scale': 1, 'transform': 0, 'x': 0, 'y': 0}
IDENTITY = {
    'camera': 0,
    'device': 'test-device',
    'capture': [48, 64],
    'display': {k: GEOMETRY[k] for k in ('name', 'width', 'height', 'scale', 'transform')},
}


def lines(*items: Any) -> io.StringIO:
    return io.StringIO(''.join(json.dumps(item) + '\n' for item in items))


class InboxTests(unittest.TestCase):
    def test_configure_flood_is_coalesced_and_latest_values_win(self):
        inbox = CommandInbox(limit=4)
        for i in range(500):
            inbox.put({'name': 'configure', 'cutoff': 1 + i, 'beta': 0.1})
        inbox.put({'name': 'configure', 'beta': 0.9})
        inbox.put({'name': 'configure', 'cutoff': None})
        self.assertEqual(inbox.drain(), [{'name': 'configure', 'cutoff': 500, 'beta': 0.9}])
        self.assertEqual(inbox.drain(), [])

    def test_invalid_configure_value_does_not_spoil_valid_ones(self):
        inbox = CommandInbox()
        inbox.put({'name': 'configure', 'cutoff': -1})
        inbox.put({'name': 'configure', 'beta': 1.0})
        self.assertEqual(inbox.drain(), [{'name': 'configure', 'beta': 1.0}])
        self.assertIn('cutoff', inbox.take_rejection())
        self.assertIsNone(inbox.take_rejection())
        # Same message, mixed values: only the valid one is kept.
        inbox.put({'name': 'configure', 'cutoff': 3, 'beta': math.nan})
        inbox.put({'name': 'configure', 'cutoff': 'x'})
        self.assertEqual(inbox.drain(), [{'name': 'configure', 'cutoff': 3.0}])
        self.assertIsNotNone(inbox.take_rejection())
        # An invalid value never overwrites an earlier valid one.
        inbox.put({'name': 'configure', 'cutoff': 2, 'beta': 0.5})
        inbox.put({'name': 'configure', 'cutoff': 0, 'beta': True})
        self.assertEqual(inbox.drain(), [{'name': 'configure', 'cutoff': 2.0, 'beta': 0.5}])
        inbox.put({'name': 'configure', 'cutoff': -5})
        self.assertEqual(inbox.drain(), [])

    def test_alternating_state_commands_never_fill_the_queue(self):
        inbox = CommandInbox(limit=3)
        for i in range(1000):
            inbox.put({'name': 'camera_status', 'value': i % 2})
            inbox.put({'name': 'pause_calibration', 'value': (i + 1) % 2})
        self.assertEqual(
            inbox.drain(),
            [
                {'name': 'camera_status', 'value': 1},
                {'name': 'pause_calibration', 'value': 0},
            ],
        )

    def test_state_commands_keep_arrival_order_relative_to_other_commands(self):
        inbox = CommandInbox()
        inbox.put({'name': 'camera_status', 'value': 0})
        inbox.put({'name': 'calibrate'})
        inbox.put({'name': 'camera_status', 'value': 1})
        inbox.put({'name': 'other'})
        inbox.put({'name': 'pause_calibration', 'value': 1})
        inbox.put({'name': 'configure', 'cutoff': 2})
        self.assertEqual(
            [(m['name'], m.get('value')) for m in inbox.drain()],
            [
                ('calibrate', None),
                ('camera_status', 1),
                ('other', None),
                ('pause_calibration', 1),
                ('configure', None),
            ],
        )
        # calibrate after camera_status(False) must still be able to re-enable it
        inbox.put({'name': 'camera_status', 'value': 0})
        inbox.put({'name': 'calibrate'})
        self.assertEqual([m['name'] for m in inbox.drain()], ['camera_status', 'calibrate'])
        inbox.put({'name': 'calibrate'})
        inbox.put({'name': 'camera_status', 'value': 0})
        self.assertEqual([m['name'] for m in inbox.drain()], ['calibrate', 'camera_status'])

    def test_only_non_idempotent_commands_count_toward_the_bound(self):
        inbox = CommandInbox(limit=3)
        for name in ('calibrate', 'other', 'calibrate'):
            inbox.put({'name': name})
        inbox.put({'name': 'camera_status', 'value': 1})
        inbox.put({'name': 'configure', 'cutoff': 1})
        with self.assertRaises(ProtocolError):
            inbox.put({'name': 'other'})
        inbox = CommandInbox(limit=3)
        for _ in range(50):
            inbox.put({'name': 'calibrate'})
        self.assertEqual(len(inbox.drain()), 1)

    def test_malformed_commands_are_protocol_errors(self):
        inbox = CommandInbox()
        for bad in ([1], 7, 'text', None, {}, {'name': 3}):
            with self.assertRaises(ProtocolError):
                inbox.put(bad)


class ReaderTests(unittest.TestCase):
    def run_reader(self, stream):
        inbox, stopping, errors = CommandInbox(), threading.Event(), []
        read_commands(stream, inbox, stopping, errors.append)
        return inbox, stopping, errors

    def test_configure_flood_never_stops_the_worker(self):
        flood = [{'name': 'configure', 'cutoff': 1 + i / 10, 'beta': 0.5} for i in range(300)]
        inbox, stopping, errors = self.run_reader(lines(*flood, {'name': 'calibrate'}))
        self.assertEqual(errors, [])
        self.assertTrue(stopping.is_set())  # only because the stream ended
        self.assertEqual(
            inbox.drain(),
            [{'name': 'configure', 'cutoff': 1 + 299 / 10, 'beta': 0.5}, {'name': 'calibrate'}],
        )

    def test_non_object_json_fails_closed_with_an_error_not_an_exception(self):
        for payload in ('[1, 2]\n', '5\n', '"x"\n', 'null\n', '{"nope": 1}\n', 'not json\n'):
            with self.subTest(payload=payload):
                inbox, stopping, errors = self.run_reader(io.StringIO(payload))
                self.assertTrue(stopping.is_set())
                self.assertEqual(len(errors), 1)
                self.assertIn('Invalid tracker command', errors[0])
                self.assertEqual(inbox.drain(), [])

    def test_oversized_and_deeply_nested_lines_fail_closed(self):
        for payload in ('{"name": "' + 'a' * 9000 + '"}\n', '[' * 7000 + '\n'):
            _, stopping, errors = self.run_reader(io.StringIO(payload))
            self.assertTrue(stopping.is_set())
            self.assertEqual(len(errors), 1)

    def test_stop_command_stops_without_an_error(self):
        inbox, stopping, errors = self.run_reader(
            lines({'name': 'calibrate'}, {'name': 'stop'}, {'name': 'camera_status'})
        )
        self.assertTrue(stopping.is_set())
        self.assertEqual(errors, [])
        self.assertEqual(inbox.drain(), [{'name': 'calibrate'}])


class ArgumentTests(unittest.TestCase):
    def parse(self, *extra):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            main(['--geometry', json.dumps(GEOMETRY), *extra])
        return raised.exception.code

    def test_invalid_numeric_arguments_are_rejected_before_anything_starts(self):
        for extra in (
            ('--cutoff', '0'),
            ('--cutoff', '-1'),
            ('--cutoff', 'nan'),
            ('--cutoff', 'inf'),
            ('--beta', '-0.1'),
            ('--beta', 'nan'),
            ('--beta', 'inf'),
            ('--camera', '-1'),
        ):
            with self.subTest(extra=extra):
                self.assertEqual(self.parse(*extra), 2)

    def test_invalid_geometry_is_rejected(self):
        for geometry in ('[]', '{}', 'nope', json.dumps({**GEOMETRY, 'width': 0})):
            with (
                self.subTest(geometry=geometry),
                contextlib.redirect_stderr(io.StringIO()),
                self.assertRaises(SystemExit),
            ):
                main(['--geometry', geometry])


class Control:
    """Per-test hooks shared with the fakes."""

    write = None
    hook = None
    inbox = None
    smoother_calls = None
    out = None


class FakeCamera:
    stop_result = True

    def __init__(self, index):
        self.error = ''
        self.fps = 30.0
        self.sequence = 0
        self.clock = Control.clock
        self.start_hook = Control.start_hook

    def start(self):
        if self.start_hook:
            self.start_hook()

    def snapshot(self):
        time.sleep(0.0005)
        self.sequence += 1
        return np.zeros((48, 64, 3), dtype='uint8'), self.clock(), self.sequence

    def stop(self):
        return self.stop_result


class FakeTracker:
    instances: ClassVar[list[Any]] = []

    def __init__(self):
        FakeTracker.instances.append(self)
        self.model = None
        self.uncertainty = 80.0
        self.profile_problem = None
        self.feature_calls = 0
        self.predict_calls = 0
        self.closed = 0
        self.saved = None
        self.load_result = False
        self.validate_error = None
        self.reset_error = None
        self.save_error = None

    def load(self, path, identity):
        self.profile_problem = Control.load_problem
        return Control.load_result

    def features(self, frame):
        self.feature_calls += 1
        if Control.hook:
            Control.hook(self)
        return np.full(10, 0.1), False

    def predict(self, features):
        self.predict_calls += 1
        return np.array([500.0, 400.0]) if self.model is not None else None

    def fit(self, features, labels):
        self.model = object()

    def validate(self, errors):
        if Control.validate_error:
            self.model = None
            raise ValueError(Control.validate_error)
        return {'p95_error_px': 10.0}

    def save(self, path, identity, quality):
        self.saved = (path, quality)
        if Control.save_error:
            raise Control.save_error

    def reset(self):
        if Control.reset_error:
            raise Control.reset_error
        self.model = None

    def close(self):
        self.closed += 1


class FakeSession:
    def __init__(self, width, height, smoother=None):
        self.index = 0
        self.features, self.labels, self.errors = [], [], []
        self.failed = False
        self.calls = 0
        self.hint = None

    def collect(self, features, prediction, now, blink=False):
        self.calls += 1
        if self.index == tracking_worker.TRAINING:
            return 'validate'
        return 'fit' if self.calls == 1 else 'validate'

    def progress(self, message=None):
        return CalibrationProgress('Calibrating', (0.0, 0.0), self.index)

    def set_paused(self, value, now):
        pass

    def advice(self, brightness=None):
        return 'Keep your head still.'


class WorkerLoopTests(unittest.TestCase):
    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.out = io.StringIO()
        read, write = os.pipe()
        self.stdin = os.fdopen(read)
        self.write_fd = write
        self.addCleanup(self.stdin.close)
        self.addCleanup(self.close_write)
        self.inboxes: list[CommandInbox] = []
        self.smoother_calls: list[tuple[Any, Any]] = []
        outer = self

        class RecordingInbox(CommandInbox):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                outer.inboxes.append(self)

        class RecordingSmoother(tracking_worker.PointSmoother):
            def configure(self, min_cutoff=None, beta=None):
                outer.smoother_calls.append((min_cutoff, beta))
                super().configure(min_cutoff, beta)

        ticks = iter(range(10**9))
        Control.clock = lambda: next(ticks) * 0.1
        Control.write = self.send
        Control.hook = None
        Control.start_hook = None
        Control.load_problem = None
        Control.load_result = False
        Control.validate_error = None
        Control.save_error = None
        Control.reset_error = None
        FakeTracker.instances = []
        FakeCamera.stop_result = True
        env = {'XDG_STATE_HOME': self.directory.name}
        patches = [
            patch.dict(os.environ, env),
            patch('sys.stdin', self.stdin),
            patch('sys.stdout', self.out),
            patch.object(tracking_worker.signal, 'signal'),
            patch.object(
                tracking_worker, 'time', SimpleNamespace(monotonic=lambda: Control.clock())
            ),
            patch.object(tracking_worker, 'Camera', FakeCamera),
            patch('eyecursor.tracker.FaceTracker', FakeTracker),
            patch.object(tracking_worker, 'CalibrationSession', FakeSession),
            patch.object(tracking_worker, 'CommandInbox', RecordingInbox),
            patch.object(tracking_worker, 'PointSmoother', RecordingSmoother),
            patch.object(tracking_worker, 'stable_device_id', lambda index: 'test-device'),
        ]
        for item in patches:
            item.start()
            self.addCleanup(item.stop)

    def close_write(self):
        with contextlib.suppress(OSError):
            os.close(self.write_fd)

    def send(self, item):
        os.write(self.write_fd, (json.dumps(item) + '\n').encode())

    def run_worker(self, *extra):
        result: list[int] = []
        thread = threading.Thread(
            target=lambda: result.append(main(['--geometry', json.dumps(GEOMETRY), *extra])),
            daemon=True,
        )
        thread.start()
        thread.join(30)
        if thread.is_alive():
            self.send({'name': 'stop'})
            thread.join(5)
            self.fail('worker did not finish')
        return result[0], [json.loads(line) for line in self.out.getvalue().splitlines()]

    @staticmethod
    def stop_after(tracker, count):
        if tracker.feature_calls >= count:
            Control.write({'name': 'stop'})

    def test_configure_flood_during_slow_startup_does_not_kill_tracking(self):
        def slow_start():
            for i in range(200):
                self.send({'name': 'configure', 'cutoff': 1 + i / 100, 'beta': 0.2})
            deadline = time.monotonic() + 10
            while self.inboxes[0].accepted < 200 and time.monotonic() < deadline:
                time.sleep(0.005)

        Control.start_hook = slow_start
        Control.hook = lambda tracker: self.stop_after(tracker, 5)
        code, events = self.run_worker('--check-only')
        self.assertEqual(code, 0)
        self.assertNotIn('error', [e['kind'] for e in events])
        self.assertEqual(self.smoother_calls, [(1 + 199 / 100, 0.2)])
        self.assertGreaterEqual(FakeTracker.instances[0].feature_calls, 5)

    def test_invalid_configure_is_reported_and_previous_values_are_kept(self):
        def hook(tracker):
            if tracker.feature_calls == 1:
                Control.write({'name': 'configure', 'cutoff': -1, 'beta': 0.3})
            elif 'ignored' in self.out.getvalue():
                Control.write({'name': 'stop'})

        Control.hook = hook
        code, events = self.run_worker('--check-only', '--cutoff', '3')
        self.assertEqual(code, 0)
        statuses = [e['message'] for e in events if e['kind'] == 'status']
        self.assertTrue(any('Smoothing setting ignored' in m for m in statuses))
        self.assertNotIn('error', [e['kind'] for e in events])

    def test_non_object_command_stops_with_an_error_event(self):
        Control.hook = lambda tracker: Control.write([1, 2, 3]) if tracker.feature_calls == 1 else 0
        code, events = self.run_worker('--check-only')
        self.assertEqual(code, 0)
        errors = [e for e in events if e['kind'] == 'error']
        self.assertEqual(len(errors), 1)
        self.assertIn('Invalid tracker command', errors[0]['message'])
        self.assertEqual(FakeTracker.instances[0].closed, 1)

    def test_save_failure_after_calibration_keeps_the_fitted_model_running(self):
        Control.save_error = OSError(28, 'No space left on device')

        def hook(tracker):
            if tracker.saved is not None and tracker.predict_calls >= 3:
                Control.write({'name': 'stop'})

        Control.hook = hook
        code, events = self.run_worker()
        kinds = [e['kind'] for e in events]
        self.assertEqual(code, 0)
        self.assertNotIn('error', kinds)
        self.assertIn('calibrated', kinds)
        problem = next(e for e in events if e['kind'] == 'status' and 'saved' in e['message'])
        self.assertIn('works for this session', problem['message'])
        self.assertGreater(
            kinds.index('status', kinds.index('calibrated')), kinds.index('calibrated')
        )
        tracker = FakeTracker.instances[0]
        self.assertIsNotNone(tracker.model)
        samples = [e['sample'] for e in events if e['kind'] == 'sample']
        self.assertTrue(samples[-1]['valid'])

    def test_unsaveable_json_is_also_not_fatal(self):
        Control.save_error = ValueError('Out of range float values are not JSON compliant')
        Control.hook = lambda tracker: (
            Control.write({'name': 'stop'})
            if tracker.saved is not None and tracker.predict_calls >= 3
            else None
        )
        code, events = self.run_worker()
        self.assertEqual(code, 0)
        self.assertIn('calibrated', [e['kind'] for e in events])
        self.assertNotIn('error', [e['kind'] for e in events])

    def test_failed_reset_surfaces_an_error_and_closes_once(self):
        Control.reset_error = RuntimeError('model construction failed')
        Control.hook = lambda tracker: (
            Control.write({'name': 'calibrate'}) if tracker.feature_calls == 1 else None
        )
        code, events = self.run_worker('--check-only')
        self.assertEqual(code, 1)
        self.assertEqual(events[-1]['kind'], 'error')
        self.assertIn('model construction failed', events[-1]['message'])
        self.assertEqual(FakeTracker.instances[0].closed, 1)

    def test_invalid_stored_profile_requires_calibration(self):
        Control.load_problem = 'Saved calibration is stale · calibrate again'
        Control.hook = lambda tracker: self.stop_after(tracker, 2)
        code, events = self.run_worker('--check-only')
        self.assertEqual(code, 0)
        self.assertIn(
            {'kind': 'status', 'message': 'Saved calibration is stale · calibrate again'}, events
        )

    def test_reused_profile_that_fails_validation_is_set_aside(self):
        path = profile_path(IDENTITY)
        path.parent.mkdir(parents=True)
        path.write_text('{}')
        Control.load_result = True
        Control.validate_error = 'Calibration was not accurate enough'
        Control.hook = lambda tracker: (
            Control.write({'name': 'stop'}) if 'not accurate' in self.out.getvalue() else None
        )
        code, events = self.run_worker()
        self.assertEqual(code, 0)
        self.assertFalse(path.exists())
        self.assertTrue(path.with_suffix('.invalid').exists())
        errors = {e['message'] for e in events if e['kind'] == 'error'}
        expected = (
            'Calibration was not accurate enough. Keep your head still. Then calibrate again.'
        )
        self.assertEqual(errors, {expected})

    def test_camera_that_will_not_stop_is_reported(self):
        FakeCamera.stop_result = False
        Control.hook = lambda tracker: self.stop_after(tracker, 2)
        _, events = self.run_worker('--check-only')
        self.assertTrue(
            any(e['kind'] == 'status' and 'did not stop' in e['message'] for e in events)
        )

    def test_stale_profiles_are_pruned_at_start(self):
        stale = Path(self.directory.name) / 'eyecursor' / 'profiles' / ('a' * 24 + '.json')
        stale.parent.mkdir(parents=True)
        stale.write_text('{}')
        old = time.time() - 9 * 86400
        os.utime(stale, (old, old))
        Control.hook = lambda tracker: self.stop_after(tracker, 2)
        self.run_worker('--check-only')
        self.assertFalse(stale.exists())


if __name__ == '__main__':
    unittest.main()
