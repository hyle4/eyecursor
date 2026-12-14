# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import contextlib
import io
import json
import os
import runpy
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

try:
    from PySide6.QtWidgets import QApplication

    from eyecursor import main as main_module
    from eyecursor.main import _number, build_parser, main
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, 'Qt packages unavailable')
class ParserTests(unittest.TestCase):
    def test_defaults(self):
        args = build_parser().parse_args([])
        self.assertFalse(any([args.demo, args.headless, args.smoke, args.baseline]))
        self.assertFalse(args.enable_actions)
        self.assertIsNone(args.benchmark_output)
        self.assertIsInstance(args.config, Path)
        self.assertIsInstance(args.socket, Path)

    def test_every_flag_and_path_option(self):
        args = build_parser().parse_args(
            [
                '--demo',
                '--headless',
                '--smoke',
                '--baseline',
                '--enable-actions',
                '--config',
                '/c.json',
                '--socket',
                '/s.sock',
                '--benchmark-output',
                '/m.json',
            ]
        )
        self.assertTrue(all([args.demo, args.headless, args.smoke, args.baseline]))
        self.assertTrue(args.enable_actions)
        self.assertEqual(
            (args.config, args.socket, args.benchmark_output),
            (Path('/c.json'), Path('/s.sock'), Path('/m.json')),
        )

    def test_unknown_option_is_a_usage_error(self):
        with contextlib.redirect_stderr(io.StringIO()), self.assertRaises(SystemExit) as raised:
            build_parser().parse_args(['--fly'])
        self.assertEqual(raised.exception.code, 2)

    def test_number_accepts_only_real_numbers(self):
        self.assertEqual(_number(3), 3.0)
        self.assertEqual(_number(2.5), 2.5)
        for value in (True, '4', None, [1]):
            self.assertEqual(_number(value, 9), 9)
        self.assertEqual(_number('x'), 0)


@unittest.skipIf(QApplication is None, 'Qt packages unavailable')
class MainTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.app = QApplication.instance() or QApplication([])
        cls.app.setQuitOnLastWindowClosed(False)

    def setUp(self):
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        self.root = Path(self.directory.name)
        # main() mutates QT_* variables and installs signal handlers; keep both contained.
        environment = patch.dict(os.environ, {'XDG_CACHE_HOME': str(self.root / 'cache')})
        environment.start()
        self.addCleanup(environment.stop)
        signals = patch.object(main_module.signal, 'signal')
        self.signal = signals.start()
        self.addCleanup(signals.stop)
        # One QApplication may exist per process; main() must receive the shared one.
        factory = patch.object(main_module, 'QApplication', side_effect=lambda argv: self.app)
        self.factory = factory.start()
        self.addCleanup(factory.stop)

    def argv(self, *flags):
        return [
            'eyecursor',
            *flags,
            '--config',
            str(self.root / 'settings.json'),
            '--socket',
            str(self.root / 'control.sock'),
        ]

    def run_main(self, *flags):
        output, errors = io.StringIO(), io.StringIO()
        with (
            patch.object(sys, 'argv', self.argv(*flags)),
            contextlib.redirect_stdout(output),
            contextlib.redirect_stderr(errors),
        ):
            code = main()
        return code, output.getvalue(), errors.getvalue()

    def test_smoke_requires_demo(self):
        with self.assertRaises(SystemExit) as raised:
            self.run_main('--smoke')
        self.assertEqual(raised.exception.code, 2)
        self.factory.assert_not_called()

    def test_demo_smoke_runs_one_confirmed_action_and_writes_metrics(self):
        report = self.root / 'out' / 'metrics.json'
        code, output, errors = self.run_main(
            '--demo', '--headless', '--smoke', '--benchmark-output', str(report)
        )
        self.assertEqual((code, errors), (0, ''))
        summary = json.loads(output.strip().splitlines()[-1])
        self.assertEqual(summary['demo_activations'], 1)
        self.assertEqual(summary['metrics']['counts'].get('successful_actions'), 1)
        self.assertEqual(json.loads(report.read_text())['version'], 1)
        self.assertTrue((self.root / 'cache' / 'eyecursor' / 'sonar-demo.png').is_file())
        self.assertEqual(os.environ['QT_QPA_PLATFORM'], 'offscreen')

    def test_headless_without_demo_starts_and_quits_by_itself(self):
        code, output, errors = self.run_main('--headless')
        self.assertEqual((code, output, errors), (0, '', ''))

    def test_unwritable_benchmark_output_makes_the_exit_status_fail(self):
        blocker = self.root / 'blocker'
        blocker.write_text('a file, not a directory')
        code, _, errors = self.run_main(
            '--headless', '--benchmark-output', str(blocker / 'metrics.json')
        )
        self.assertEqual(code, 1)
        self.assertIn('Benchmark metrics could not be saved', errors)

    def test_signal_handlers_schedule_a_shutdown(self):
        self.run_main('--headless')
        registered = {call.args[0]: call.args[1] for call in self.signal.call_args_list}
        self.assertEqual(set(registered), {main_module.signal.SIGINT, main_module.signal.SIGTERM})
        with patch.object(main_module.QTimer, 'singleShot') as schedule:
            registered[main_module.signal.SIGTERM](15, None)
        self.assertEqual(schedule.call_args.args[0], 0)

    def test_exit_status_combines_the_event_loop_result_and_failure_flags(self):
        for smoke_failed, failed, loop, expected in (
            (False, False, 0, 0),
            (False, False, 7, 7),
            (True, False, 0, 1),
            (False, True, 0, 1),
        ):
            with self.subTest(smoke_failed=smoke_failed, failed=failed, loop=loop):
                fake_app = MagicMock()
                fake_app.exec.return_value = loop
                fake_controller = MagicMock(smoke_failed=smoke_failed, failed=failed)
                self.factory.side_effect = lambda argv, fake_app=fake_app: fake_app
                with (
                    patch.object(main_module, 'Controller', return_value=fake_controller),
                    patch.object(sys, 'argv', self.argv('--demo')),
                ):
                    self.assertEqual(main(), expected)
                fake_app.setQuitOnLastWindowClosed.assert_called_once_with(False)
                fake_app.setApplicationName.assert_called_once_with('Eyecursor Sonar')
                fake_app.aboutToQuit.connect.assert_called_once_with(fake_controller.shutdown)

    def test_module_entry_point_calls_main(self):
        with patch.object(main_module, 'main', return_value=0) as entry:
            runpy.run_module('eyecursor', run_name='__main__')
        entry.assert_called_once_with()


if __name__ == '__main__':
    unittest.main()
