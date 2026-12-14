# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import os

os.environ['QT_QPA_PLATFORM'] = 'offscreen'
import tempfile
import unittest
from pathlib import Path

try:
    from PySide6.QtWidgets import QApplication

    from eyecursor.desktop_link import DesktopLink, valid_geometry
except ImportError:
    QApplication = None

GEOMETRY = {'name': 'DP-1', 'x': 0, 'y': 0, 'width': 1920, 'height': 1080, 'scale': 1}
TARGET = {
    'identity': 'a',
    'window': 'w',
    'revision': 'r',
    'bounds': {'x': 1, 'y': 2, 'width': 30, 'height': 10},
    'label': 'Save',
}


@unittest.skipIf(QApplication is None, 'Qt packages unavailable')
class DesktopLinkTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.link = DesktopLink(Path(self.directory.name) / 's', local=True)
        self.addCleanup(self.link.close)
        self.events = []
        link = self.link
        link.command.connect(lambda *a: self.events.append(('command', *a)))
        link.targets.connect(lambda *a: self.events.append(('targets', *a)))
        link.targets_invalid.connect(lambda: self.events.append(('invalid',)))
        link.context.connect(lambda *a: self.events.append(('context', *a)))
        link.unavailable.connect(lambda *a: self.events.append(('unavailable', *a)))
        link.action_result.connect(lambda *a: self.events.append(('result', *a)))
        link.scroll_failed.connect(lambda: self.events.append(('scroll_failed',)))

    def feed(self, *messages):
        for message in messages:
            self.link.bridge.incoming.put(message)
        self.link.poll()

    def test_valid_messages_become_signals_in_order(self):
        self.feed(
            {'kind': 'command', 'name': 'begin'},
            {'kind': 'context', 'window': 'w', 'geometry': GEOMETRY},
            {'kind': 'targets', 'window': 'w', 'timestamp': 1, 'available': True, 'targets': []},
            {'kind': 'unavailable'},
            {'kind': 'result', 'success': False, 'latency_ms': 3},
            {'kind': 'scroll_result', 'success': True},
            {'kind': 'scroll_result', 'success': False},
            {'kind': 'something_else'},
        )
        self.assertEqual(
            self.events,
            [
                ('command', 'begin', 'Cancelled'),
                ('context', 'w', GEOMETRY),
                ('targets', 'w', [], 1.0, True),
                ('unavailable', 'Desktop helper disconnected'),
                ('result', False, 3.0),
                ('scroll_failed',),
            ],
        )

    def test_bad_target_payloads_signal_invalid_and_good_ones_still_parse(self):
        bad = {'kind': 'targets', 'window': 'w', 'timestamp': 1, 'available': True}
        with self.assertLogs('eyecursor.desktop_link', 'WARNING'):
            self.feed(
                {**bad, 'targets': [{'bounds': {}}]},
                {
                    **bad,
                    'targets': [{**TARGET, 'bounds': {'x': 0, 'y': 0, 'width': 0, 'height': 1}}],
                },
                {**bad, 'targets': 'nope'},
                {**bad, 'targets': [TARGET]},
            )
        self.assertEqual([event[0] for event in self.events], ['invalid'] * 3 + ['targets'])
        self.assertEqual(self.events[-1][2][0].label, 'Save')

    def test_out_of_range_integers_are_dropped_and_the_queue_keeps_draining(self):
        huge = 10**400
        bad_bounds = {**TARGET, 'bounds': {'x': huge, 'y': 0, 'width': 1, 'height': 1}}
        with self.assertLogs('eyecursor.desktop_link', 'WARNING'):
            self.feed(
                {
                    'kind': 'targets',
                    'window': 'w',
                    'timestamp': huge,
                    'available': True,
                    'targets': [],
                },
                {
                    'kind': 'targets',
                    'window': 'w',
                    'timestamp': 1,
                    'available': True,
                    'targets': [bad_bounds],
                },
                {'kind': 'result', 'success': True, 'latency_ms': huge},
                {'kind': 'context', 'window': 'w', 'geometry': {**GEOMETRY, 'width': huge}},
                {'kind': 'result', 'success': True, 'latency_ms': 4},
            )
        self.assertEqual([event[0] for event in self.events], ['invalid', 'invalid', 'result'])
        self.assertEqual(self.events[-1], ('result', True, 4.0))
        self.assertTrue(self.link.bridge.incoming.empty())

    def test_geometry_validation(self):
        self.assertTrue(valid_geometry(GEOMETRY))
        for bad in (None, {}, {'name': 'x'}, {**GEOMETRY, 'width': 0}, {**GEOMETRY, 'name': 3}):
            self.assertFalse(valid_geometry(bad))


if __name__ == '__main__':
    unittest.main()
