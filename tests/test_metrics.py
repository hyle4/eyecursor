# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from eyecursor.metrics import Metrics


class PercentileTests(unittest.TestCase):
    def test_empty_input_has_no_percentile(self) -> None:
        self.assertIsNone(Metrics.percentile([]))

    def test_nearest_rank_on_unsorted_input(self) -> None:
        values = [5, 1, 4, 2, 3]
        self.assertEqual(Metrics.percentile(values, 0.5), 3)
        self.assertEqual(Metrics.percentile(values, 0.95), 5)
        self.assertEqual(Metrics.percentile(values, 0.2), 1)

    def test_proportion_bounds_never_index_outside_the_data(self) -> None:
        self.assertEqual(Metrics.percentile([7.0], 0), 7.0)
        self.assertEqual(Metrics.percentile([7.0], 1), 7.0)
        self.assertEqual(Metrics.percentile([1, 2], 0), 1)
        self.assertEqual(Metrics.percentile([1, 2], 5), 2)

    def test_values_are_rounded_and_generators_accepted(self) -> None:
        self.assertEqual(Metrics.percentile((x / 3 for x in range(1, 4)), 1), 1.0)
        self.assertEqual(Metrics.percentile([1.23456], 0.95), 1.23)


class ReportTests(unittest.TestCase):
    def test_windows_are_bounded_to_the_latest_512_observations(self) -> None:
        metrics = Metrics()
        for value in range(1000):
            metrics.frame_ages.append(value)
        self.assertEqual(len(metrics.frame_ages), 512)
        self.assertEqual(min(metrics.frame_ages), 488)
        self.assertEqual(metrics.report()['frame_age_p95_ms'], 974)

    def test_report_makes_no_comfort_claim_and_keeps_counts(self) -> None:
        metrics = Metrics('baseline')
        metrics.counts['attempts'] += 2
        report = metrics.report()
        self.assertEqual(report['mode'], 'baseline')
        self.assertEqual(report['counts'], {'attempts': 2})
        self.assertIs(report['measured_comfort_improvement'], False)
        self.assertIsNone(report['acquisition_p95_ms'])
        self.assertTrue(all(v is None for v in report['human_evaluation'].values()))
        json.dumps(report)  # Must be serialisable as is.

    def test_duration_follows_the_monotonic_clock(self) -> None:
        with patch('eyecursor.metrics.time.monotonic', side_effect=[100.0, 112.5]):
            metrics = Metrics()
            self.assertEqual(metrics.report()['duration_seconds'], 12.5)


class SaveTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)

    def test_save_creates_parents_and_leaves_no_temporary_file(self) -> None:
        target = self.root / 'a' / 'b' / 'report.json'
        Metrics().save(target)
        self.assertEqual(json.loads(target.read_text())['version'], 1)
        self.assertEqual([p.name for p in target.parent.iterdir()], ['report.json'])

    def test_save_replaces_an_existing_report_atomically(self) -> None:
        target = self.root / 'report.json'
        target.write_text('old')
        Metrics('sonar').save(target)
        self.assertEqual(json.loads(target.read_text())['mode'], 'sonar')

    def test_failed_replace_removes_the_temporary_file_and_keeps_the_old_report(self) -> None:
        target = self.root / 'report.json'
        target.write_text('old')
        with (
            patch('eyecursor.metrics.os.replace', side_effect=OSError('disk full')),
            self.assertRaises(OSError),
        ):
            Metrics().save(target)
        self.assertEqual(target.read_text(), 'old')
        self.assertEqual(sorted(p.name for p in self.root.iterdir()), ['report.json'])

    def test_a_directory_as_destination_is_an_oserror(self) -> None:
        with self.assertRaises(OSError):
            Metrics().save(self.root)
        self.assertEqual(os.listdir(self.root), [])


if __name__ == '__main__':
    unittest.main()
