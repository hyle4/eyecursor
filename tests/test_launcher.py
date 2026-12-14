# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Check launcher installation and restart behavior without touching the desktop."""

import io
import os
import shutil
import stat
import subprocess
import tempfile
import time
import unittest
from collections.abc import Callable
from contextlib import redirect_stdout
from pathlib import Path
from unittest import mock

from scripts import install_launcher
from scripts.install_launcher import install, render_launcher

from eyecursor import paths

ROOT = Path(__file__).resolve().parent.parent


class LauncherTests(unittest.TestCase):
    def test_icon_comes_from_the_package_and_is_escaped(self) -> None:
        self.assertIn(f'\nIcon={paths.icon_path()}\n', render_launcher(Path('/opt/x')))
        with mock.patch.object(paths, 'icon_path', return_value=Path('/a b/c\\d.svg')):
            self.assertIn('\nIcon=/a b/c\\\\d.svg\n', render_launcher(Path('/opt/x')))

    def test_uninstall_removes_installed_and_staged_entries(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            environment = {
                'HOME': directory,
                'XDG_DATA_HOME': str(home / 'data'),
                'XDG_CACHE_HOME': str(home / 'cache'),
                'PATH': '/nonexistent',
            }
            with mock.patch.dict(os.environ, environment), redirect_stdout(io.StringIO()) as out:
                self.assertEqual(install_launcher.main(['--uninstall']), 0)
                self.assertIn('No launcher', out.getvalue())
                self.assertEqual(install_launcher.main(['--install']), 0)
                installed = home / 'data/applications/eyecursor-sonar.desktop'
                staged = home / 'cache/eyecursor/desktop-integration/eyecursor-sonar.desktop'
                self.assertTrue(installed.is_file())
                self.assertTrue(staged.is_file())
                self.assertEqual(install_launcher.main(['--uninstall']), 0)
                self.assertFalse(installed.exists())
                self.assertFalse(staged.exists())
                self.assertEqual(install_launcher.main(['--uninstall']), 0)

    def test_install_is_idempotent_and_preserves_previous_entry(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            destination = Path(directory) / 'applications/eyecursor.desktop'
            self.assertIsNone(install(destination, 'first'))
            original = destination.stat().st_mtime_ns
            self.assertIsNone(install(destination, 'first'))
            self.assertEqual(original, destination.stat().st_mtime_ns)
            backup = install(destination, 'second')
            self.assertEqual(backup.read_text(), 'first')
            self.assertEqual(destination.read_text(), 'second')
            self.assertEqual(destination.stat().st_mode & 0o777, 0o644)

    @unittest.skipUnless(
        shutil.which('desktop-file-validate'), 'Desktop Entry validator unavailable'
    )
    def test_desktop_entry_handles_special_path_characters(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            entry = Path(directory) / 'sonar.desktop'
            entry.write_text(
                render_launcher(Path('/tmp/Source "quoted" $value `literal` 50% \\ path'))
            )
            subprocess.run(['desktop-file-validate', str(entry)], check=True, capture_output=True)
            self.assertIn('50%%', entry.read_text())

    def launch_environment(self, home: Path) -> dict[str, str]:
        return {**os.environ, 'HOME': str(home), 'XDG_STATE_HOME': str(home / 'state')}

    def fake_root(self, root: Path, run_script: str) -> None:
        (root / 'scripts').mkdir()
        shutil.copy2(ROOT / 'scripts/launch.sh', root / 'scripts/launch.sh')
        (root / 'scripts/run.sh').write_text(run_script)
        (root / 'scripts/run.sh').chmod(0o755)

    @unittest.skipUnless(shutil.which('flock'), 'flock unavailable')
    def test_launch_logs_to_state_directory_and_rotates(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            home = Path(directory)
            root = home / 'checkout'
            root.mkdir()
            self.fake_root(root, '#!/usr/bin/env bash\necho "app ran $*"\n')
            state = home / 'state/eyecursor'
            state.mkdir(parents=True, mode=0o755)
            (state / 'launch.log').write_text('x' * (1024 * 1024 + 1))
            subprocess.run(
                [str(root / 'scripts/launch.sh'), '--demo'],
                cwd=root,
                env=self.launch_environment(home),
                check=True,
            )
            self.assertEqual(stat.S_IMODE(state.stat().st_mode), 0o700)
            self.assertEqual((state / 'launch.log.1').stat().st_size, 1024 * 1024 + 1)
            text = (state / 'launch.log').read_text()
            self.assertRegex(text, r'Eyecursor launch: \d{4}-\d\d-\d\dT\d\d:\d\d:\d\dZ')
            self.assertIn('app ran --demo', text)
            self.assertLess(len(text), 1000)
            self.assertFalse((root / '.cache').exists())
            subprocess.run(
                [str(root / 'scripts/launch.sh')],
                cwd=root,
                env=self.launch_environment(home),
                check=True,
            )
            self.assertEqual((state / 'launch.log.1').stat().st_size, 1024 * 1024 + 1)

    @unittest.skipUnless(shutil.which('flock'), 'flock unavailable')
    def test_second_launch_stops_previous_instance_and_reads_current_source(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'src').mkdir()
            self.fake_root(root, '#!/usr/bin/env bash\nexec /usr/bin/python3 src/fake_app.py\n')
            (root / 'src/fake_app.py').write_text(
                'import os, signal, time\nfrom pathlib import Path\n'
                'signal.signal(signal.SIGTERM, lambda *_: exit(0))\n'
                'Path("pid").write_text(str(os.getpid()))\n'
                'Path("loaded").write_text(Path("version").read_text())\n'
                'while True: time.sleep(.02)\n'
            )
            (root / '.venv/bin').mkdir(parents=True)
            ctl = root / '.venv/bin/eyecursor-ctl'
            ctl.write_text(
                '#!/usr/bin/python3\nimport os, signal\nfrom pathlib import Path\n'
                'os.kill(int(Path("pid").read_text()), signal.SIGTERM)\n'
            )
            ctl.chmod(0o755)
            (root / 'version').write_text('old')
            environment = self.launch_environment(root / 'home')
            first = subprocess.Popen([str(root / 'scripts/launch.sh')], cwd=root, env=environment)
            second = None
            try:
                self.wait_for(lambda: (root / 'loaded').exists())
                self.assertEqual((root / 'loaded').read_text(), 'old')
                (root / 'version').write_text('new')
                second = subprocess.Popen(
                    [str(root / 'scripts/launch.sh')], cwd=root, env=environment
                )
                self.wait_for(lambda: first.poll() is not None)
                self.wait_for(lambda: (root / 'loaded').read_text() == 'new')
                self.assertIsNone(second.poll())
                self.assertNotEqual(int((root / 'pid').read_text()), first.pid)
            finally:
                for process in (second, first):
                    if process is not None and process.poll() is None:
                        process.terminate()
                        process.wait(timeout=3)

    def wait_for(self, predicate: Callable[[], bool]) -> None:
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.02)
        self.fail('Launcher did not reach the expected state')


if __name__ == '__main__':
    unittest.main()
