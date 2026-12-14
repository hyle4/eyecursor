# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Bootstrap, install.sh, soak and shell-script hygiene, all against a temporary home."""

import io
import json
import os
import shutil
import subprocess
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager, redirect_stderr
from pathlib import Path
from unittest import mock

import bootstrap
import soak

ROOT = Path(__file__).resolve().parent.parent
SCRIPTS = sorted((ROOT / 'scripts').glob('*.sh'))
FAKE_UV = '#!/bin/sh\necho "$*" >> "$FAKE_LOG"\nexit "${FAKE_UV_RC:-0}"\n'


@contextmanager
def fake_uv(rc: int = 0) -> Iterator[Path]:
    with tempfile.TemporaryDirectory() as directory:
        fakebin = Path(directory)
        (fakebin / 'uv').write_text(FAKE_UV)
        (fakebin / 'uv').chmod(0o755)
        environment = {
            'PATH': str(fakebin),
            'FAKE_LOG': str(fakebin / 'calls.log'),
            'FAKE_UV_RC': str(rc),
        }
        with mock.patch.dict(os.environ, environment):
            yield fakebin / 'calls.log'


class BootstrapTests(unittest.TestCase):
    def test_sync_command_is_frozen_and_optionally_offline(self) -> None:
        self.assertEqual(bootstrap.sync_command(offline=False), ['uv', 'sync', '--frozen'])
        self.assertEqual(
            bootstrap.sync_command(offline=True), ['uv', 'sync', '--frozen', '--offline']
        )

    def test_missing_uv_explains_how_to_install_it(self) -> None:
        err = io.StringIO()
        with mock.patch.dict(os.environ, {'PATH': '/nonexistent'}), redirect_stderr(err):
            self.assertEqual(bootstrap.main([]), 1)
        self.assertIn('uv is required', err.getvalue())
        self.assertIn('astral.sh', err.getvalue())

    def test_runs_uv_sync_frozen(self) -> None:
        with fake_uv() as log:
            self.assertEqual(bootstrap.main([]), 0)
            self.assertEqual(bootstrap.main(['--offline']), 0)
            self.assertEqual(
                log.read_text().splitlines(), ['sync --frozen', 'sync --frozen --offline']
            )

    def test_uv_failure_is_reported(self) -> None:
        err = io.StringIO()
        with fake_uv(rc=3), redirect_stderr(err):
            self.assertEqual(bootstrap.main(['--offline']), 3)
        self.assertIn('status 3', err.getvalue())

    def test_retired_offline_machinery_is_gone(self) -> None:
        text = (ROOT / 'scripts/bootstrap.py').read_text()
        for retired in ('retained', 'reports/', 'requirements.offline', '.pth', 'matplotlib'):
            self.assertNotIn(retired, text)


class InstallShellTests(unittest.TestCase):
    def run_install(self, *arguments: str) -> subprocess.CompletedProcess[str]:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            (home / 'bin').mkdir()
            environment = {
                'HOME': directory,
                'XDG_CONFIG_HOME': str(home / 'config'),
                'XDG_STATE_HOME': str(home / 'state'),
                'XDG_CACHE_HOME': str(home / 'cache'),
                'XDG_DATA_HOME': str(home / 'data'),
                'PATH': f'{home / "bin"}:/usr/bin:/bin',
            }
            return subprocess.run(
                ['bash', str(ROOT / 'scripts/install.sh'), *arguments],
                env=environment,
                capture_output=True,
                text=True,
                check=False,
            )

    def test_bad_option_combinations_are_rejected(self) -> None:
        for arguments in (
            ['--bogus'],
            ['--start', '--workspace-only'],
            ['--uninstall', '--start'],
            ['--uninstall', '--offline'],
        ):
            with self.subTest(arguments=arguments):
                self.assertEqual(self.run_install(*arguments).returncode, 2)

    def test_uninstall_in_an_empty_home_succeeds_and_touches_nothing_real(self) -> None:
        result = self.run_install('--uninstall')
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertIn('Desktop integration removed', result.stdout)


class SoakTests(unittest.TestCase):
    def test_check_flags_each_failure(self) -> None:
        good = {'deliberate_actions': 360, 'unexpected_actions': 0, 'peak_traced_bytes': 10}
        self.assertEqual(soak.check(good), [])
        self.assertEqual(len(soak.check({**good, 'deliberate_actions': 359})), 1)
        self.assertEqual(len(soak.check({**good, 'unexpected_actions': 2})), 1)
        self.assertEqual(len(soak.check({**good, 'peak_traced_bytes': 5_000_000})), 1)

    def test_main_writes_the_requested_output_and_exits_non_zero_on_failure(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            output = Path(directory) / 'nested/soak.json'
            with mock.patch('builtins.print'):
                self.assertEqual(soak.main(['--output', str(output)]), 0)
                self.assertEqual(json.loads(output.read_text())['deliberate_actions'], 360)
                with mock.patch.object(soak, 'EXPECTED_ACTIONS', 1), redirect_stderr(io.StringIO()):
                    self.assertEqual(soak.main(['--output', str(output)]), 1)

    def test_default_output_is_in_the_cache_directory(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            expected = Path(directory) / 'eyecursor/virtual-soak.json'
            with (
                mock.patch.dict(os.environ, {'XDG_CACHE_HOME': directory}),
                mock.patch.object(soak, 'run', return_value={}),
                mock.patch.object(soak, 'check', return_value=[]),
                mock.patch('builtins.print'),
            ):
                self.assertEqual(soak.main([]), 0)
            self.assertTrue(expected.is_file())

    def test_no_assert_statements(self) -> None:
        self.assertNotIn('\nassert ', (ROOT / 'scripts/soak.py').read_text())


class ShellHygieneTests(unittest.TestCase):
    def test_scripts_parse(self) -> None:
        for script in SCRIPTS:
            with self.subTest(script=script.name):
                subprocess.run(['bash', '-n', str(script)], check=True)

    @unittest.skipUnless(shutil.which('shellcheck'), 'shellcheck unavailable')
    def test_scripts_pass_shellcheck(self) -> None:
        subprocess.run(['shellcheck', *map(str, SCRIPTS)], check=True)

    def test_run_script_uses_xdg_cache_and_exec(self) -> None:
        text = (ROOT / 'scripts/run.sh').read_text()
        self.assertIn('MPLCONFIGDIR="${XDG_CACHE_HOME:-$HOME/.cache}/eyecursor/matplotlib"', text)
        self.assertIn('exec .venv/bin/eyecursor "$@"', text)


if __name__ == '__main__':
    unittest.main()
