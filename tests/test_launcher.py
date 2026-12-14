"""Check launcher installation and restart behavior without touching the desktop."""

import shutil
import subprocess
import tempfile
import time
import unittest
from pathlib import Path

from scripts.install_launcher import install, render_launcher

ROOT = Path(__file__).resolve().parent.parent


class LauncherTests(unittest.TestCase):
    def test_install_is_idempotent_and_preserves_previous_entry(self):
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
    def test_desktop_entry_handles_special_path_characters(self):
        with tempfile.TemporaryDirectory() as directory:
            entry = Path(directory) / 'sonar.desktop'
            entry.write_text(
                render_launcher(Path('/tmp/Source "quoted" $value `literal` 50% \\ path'))
            )
            subprocess.run(['desktop-file-validate', str(entry)], check=True, capture_output=True)
            self.assertIn('50%%', entry.read_text())

    @unittest.skipUnless(shutil.which('flock'), 'flock unavailable')
    def test_second_launch_stops_previous_instance_and_reads_current_source(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            (root / 'scripts').mkdir()
            (root / 'src').mkdir()
            shutil.copy2(ROOT / 'scripts/launch.sh', root / 'scripts/launch.sh')
            (root / 'scripts/run.sh').write_text(
                '#!/usr/bin/env bash\nexec /usr/bin/python3 src/fake_app.py\n'
            )
            (root / 'scripts/run.sh').chmod(0o755)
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
            first = subprocess.Popen([str(root / 'scripts/launch.sh')], cwd=root)
            second = None
            try:
                self.wait_for(lambda: (root / 'loaded').exists())
                self.assertEqual((root / 'loaded').read_text(), 'old')
                (root / 'version').write_text('new')
                second = subprocess.Popen([str(root / 'scripts/launch.sh')], cwd=root)
                self.wait_for(lambda: first.poll() is not None)
                self.wait_for(lambda: (root / 'loaded').read_text() == 'new')
                self.assertIsNone(second.poll())
                self.assertNotEqual(int((root / 'pid').read_text()), first.pid)
            finally:
                for process in (second, first):
                    if process is not None and process.poll() is None:
                        process.terminate()
                        process.wait(timeout=3)

    def wait_for(self, predicate):
        deadline = time.monotonic() + 4
        while time.monotonic() < deadline:
            if predicate():
                return
            time.sleep(0.02)
        self.fail('Launcher did not reach the expected state')


if __name__ == '__main__':
    unittest.main()
