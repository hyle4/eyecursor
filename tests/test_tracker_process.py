# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import json
import unittest

from eyecursor.sonar import GazeSample
from eyecursor.tracker_process import EventShapeError, LineBuffer, parse_line


def line(**message):
    return json.dumps(message).encode()


class ParseTests(unittest.TestCase):
    def test_informational_output_is_skipped(self):
        for raw in (b'', b'loading model', b'[1, 2]', b'42', line(kind='unknown'), b'\xff\xfe'):
            self.assertIsNone(parse_line(raw))

    def test_valid_events_are_typed(self):
        sample = parse_line(line(kind='sample', sample={'timestamp': 2, 'x': 1, 'valid': True}))
        self.assertEqual(sample, ('sample', GazeSample(2.0, 1.0, 0.0, True)))
        self.assertEqual(
            parse_line(line(kind='metrics', fps=30, frame_age_ms=5)), ('metrics', (30, 5))
        )
        self.assertEqual(
            parse_line(line(kind='camera_status', message='ok')), ('camera_status', ('', 'ok'))
        )
        progress = {
            'point': [1, 2],
            'phase': 'p',
            'message': 'm',
            'completed': 1,
            'total': 9,
            'samples': 3,
        }
        kind, payload = parse_line(line(kind='calibration', progress=progress))
        self.assertEqual((kind, payload['point']), ('calibration', (1.0, 2.0)))

    def test_malformed_known_events_raise(self):
        bad = [
            line(kind='sample', sample=[1]),
            line(kind='sample', sample={'x': 1}),
            line(kind='sample', sample={'timestamp': 'now'}),
            line(kind='sample', sample={'timestamp': 1, 'valid': 1}),
            line(kind='sample', sample={'timestamp': 1, 'extra': 1}),
            line(kind='metrics', fps=True, frame_age_ms=1),
            line(kind='calibration', progress={'point': [1]}),
            line(kind='calibrated', quality=[1]),
            line(kind='error'),
        ]
        for raw in bad:
            with self.subTest(raw=raw), self.assertRaises(EventShapeError):
                parse_line(raw)


class PathologicalLineTests(unittest.TestCase):
    def test_huge_numbers_and_deep_nesting_do_not_escape_the_parser(self):
        huge = b'{"kind": "metrics", "fps": 1' + b'0' * 400 + b', "frame_age_ms": 1}'
        with self.assertRaises(EventShapeError):
            parse_line(huge)
        self.assertIsNone(parse_line(b'[' * 60000))

    def test_read_output_drops_them_and_keeps_the_rest_of_the_chunk(self):
        from unittest.mock import Mock

        from PySide6.QtCore import QByteArray

        from eyecursor.tracker_process import TrackerProcess

        good = line(kind='metrics', fps=30, frame_age_ms=12)
        data = b'\n'.join(
            [
                good,
                b'{"kind": "metrics", "fps": 1' + b'0' * 400 + b', "frame_age_ms": 1}',
                good,
                b'[' * 60000,
                good,
            ]
        )
        tracker = TrackerProcess()
        tracker.process = Mock()
        tracker.process.readAllStandardOutput.return_value = QByteArray(data + b'\n')
        seen, errors = [], []
        tracker.metrics.connect(lambda fps, age: seen.append((fps, age)))
        tracker.error.connect(errors.append)
        with self.assertLogs('eyecursor.tracker_process', 'WARNING'):
            tracker.read_output()
        self.assertEqual(seen, [(30.0, 12.0)] * 3)
        self.assertEqual(errors, [])


class LineBufferTests(unittest.TestCase):
    def test_complete_lines_drain_before_any_size_check(self):
        buffer = LineBuffer(limit=10)
        lines, overflow = buffer.feed(b'aaaa\nbbbb\ncccc\ndd')
        self.assertEqual(lines, [b'aaaa', b'bbbb', b'cccc'])
        self.assertFalse(overflow)
        lines, overflow = buffer.feed(b'ee\n')
        self.assertEqual((lines, overflow), ([b'ddee'], False))

    def test_oversize_tail_or_line_overflows(self):
        buffer = LineBuffer(limit=10)
        self.assertEqual(buffer.feed(b'ok\n' + b'x' * 11), ([b'ok'], True))
        self.assertEqual(buffer.pending, bytearray())
        self.assertEqual(buffer.feed(b'y' * 11 + b'\nz\n'), ([b'z'], True))


if __name__ == '__main__':
    unittest.main()
