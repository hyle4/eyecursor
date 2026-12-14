# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import json
import os
import stat
import subprocess
import sys
import tempfile
import unittest
from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path
from unittest import mock

from eyecursor import paths
from eyecursor.config import DEFAULTS, RANGES, ConfigManager

ROOT = Path(__file__).resolve().parent.parent


@contextmanager
def xdg_environment() -> Iterator[Path]:
    """Point every XDG location at a temporary home."""
    with tempfile.TemporaryDirectory() as directory:
        home = Path(directory)
        environment = {
            'HOME': str(home),
            'XDG_CONFIG_HOME': str(home / 'config'),
            'XDG_STATE_HOME': str(home / 'state'),
            'XDG_CACHE_HOME': str(home / 'cache'),
        }
        with mock.patch.dict(os.environ, environment):
            yield home


class SettingsTests(unittest.TestCase):
    def test_atomic_roundtrip_and_retired_keys_are_dropped(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'settings.json'
            path.write_text(
                '{"dwell_time_sec": 2.5, "dwell_time_seconds": 2.5, '
                '"dwell_drift_tolerance": 9, "acquisition_ms": 190, "bogus": 1}'
            )
            config = ConfigManager(path)
            self.assertEqual(config.get('acquisition_ms'), 190)
            for retired in ('dwell_time_seconds', 'dwell_time_sec', 'dwell_drift_tolerance'):
                self.assertIsNone(config.get(retired))
                self.assertNotIn(retired, DEFAULTS)
                self.assertNotIn(retired, RANGES)
                with self.assertRaises(ValueError):
                    config.set(retired, 1)
            config.set('acquisition_ms', 200)
            config.save()
            saved = json.loads(path.read_text())
            self.assertEqual(ConfigManager(path).get('acquisition_ms'), 200)
            self.assertEqual(set(saved), set(DEFAULTS))

    def test_invalid_and_corrupt_settings_fail_closed(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'settings.json'
            path.write_text('invalid json')
            config = ConfigManager(path)
            self.assertFalse(config.get('actuation_enabled'))
            self.assertIn('could not be loaded', config.warning)
            for key, value in [
                ('sample_age_ms', 2000),
                ('sample_age_ms', float('nan')),
                ('acquisition_ms', True),
                ('theme', 'unknown'),
                ('actuation_enabled', 1),
                ('camera_index', 1.5),
            ]:
                with self.subTest(key=key, value=value), self.assertRaises(ValueError):
                    config.set(key, value)

    def test_configuration_does_not_write_on_import_or_load(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'missing.json'
            ConfigManager(path)
            self.assertFalse(path.exists())

    def test_save_is_private_and_creates_parent_directories(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'a/b/settings.json'
            config = ConfigManager(path)
            config.save()
            self.assertEqual(stat.S_IMODE(path.stat().st_mode), 0o600)
            self.assertEqual(stat.S_IMODE(path.parent.stat().st_mode), 0o700)
            self.assertEqual([p.name for p in path.parent.iterdir()], ['settings.json'])

    def test_deeply_nested_settings_warn_instead_of_crashing(self) -> None:
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'settings.json'
            path.write_text('[' * 100_000)
            config = ConfigManager(path)
            self.assertIn('could not be loaded', config.warning)
            self.assertFalse(config.get('actuation_enabled'))


class LegacyMigrationTests(unittest.TestCase):
    def legacy_checkout(self, home: Path, text: str) -> Path:
        legacy = home / 'checkout/config/settings.json'
        legacy.parent.mkdir(parents=True)
        legacy.write_text(text)
        return legacy

    def test_default_path_loads_legacy_file_without_writing(self) -> None:
        with xdg_environment() as home:
            legacy = self.legacy_checkout(home, '{"acquisition_ms": 210, "theme": "dark"}')
            with mock.patch.object(paths, 'legacy_settings_path', return_value=legacy):
                config = ConfigManager()
                self.assertEqual(config.get('acquisition_ms'), 210)
                self.assertEqual(config.get('theme'), 'dark')
                self.assertEqual(config.migrated_from, legacy)
                self.assertFalse(paths.settings_path().exists())
                config.save()
                self.assertEqual(stat.S_IMODE(paths.settings_path().stat().st_mode), 0o600)
                self.assertEqual(ConfigManager().get('acquisition_ms'), 210)
                self.assertIsNone(ConfigManager().migrated_from)

    def test_existing_xdg_file_wins_over_legacy(self) -> None:
        with xdg_environment() as home:
            legacy = self.legacy_checkout(home, '{"acquisition_ms": 210}')
            paths.settings_path().parent.mkdir(parents=True)
            paths.settings_path().write_text('{"acquisition_ms": 250}')
            with mock.patch.object(paths, 'legacy_settings_path', return_value=legacy):
                self.assertEqual(ConfigManager().get('acquisition_ms'), 250)

    def test_explicit_custom_path_never_reads_legacy(self) -> None:
        with xdg_environment() as home:
            legacy = self.legacy_checkout(home, '{"acquisition_ms": 210}')
            with mock.patch.object(paths, 'legacy_settings_path', return_value=legacy):
                config = ConfigManager(home / 'elsewhere.json')
                self.assertEqual(config.get('acquisition_ms'), DEFAULTS['acquisition_ms'])
                self.assertIsNone(config.migrated_from)

    def test_legacy_dwell_only_file_migrates_with_a_warning(self) -> None:
        with xdg_environment() as home:
            legacy = self.legacy_checkout(home, '{"dwell_time_sec": 2.5}')
            with mock.patch.object(paths, 'legacy_settings_path', return_value=legacy):
                config = ConfigManager()
                self.assertIn('Legacy cursor settings', config.warning)
                self.assertEqual(config.settings, DEFAULTS)


class StandardLibraryTests(unittest.TestCase):
    def test_config_imports_under_system_python_without_site(self) -> None:
        interpreter = paths.system_python()
        result = subprocess.run(
            [interpreter, '-S', '-c', 'import eyecursor.config'],
            env={'PYTHONPATH': str(ROOT / 'src'), 'PATH': os.environ.get('PATH', '')},
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertTrue(sys.version_info >= (3, 12))


if __name__ == '__main__':
    unittest.main()
