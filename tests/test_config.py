import json
import tempfile
import unittest
from pathlib import Path

from eyecursor.config import ConfigManager


class SettingsTests(unittest.TestCase):
    def test_legacy_key_migration_and_atomic_roundtrip(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'settings.json'
            path.write_text('{"dwell_time_sec": 2.5}')
            config = ConfigManager(path)
            self.assertEqual(config.get('dwell_time_seconds'), 2.5)
            config.set('acquisition_ms', 200)
            config.save()
            self.assertEqual(ConfigManager(path).get('acquisition_ms'), 200)
            self.assertNotIn('dwell_time_sec', json.loads(path.read_text()))

    def test_invalid_and_corrupt_settings_fail_closed(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'settings.json'
            path.write_text('invalid json')
            config = ConfigManager(path)
            self.assertFalse(config.get('actuation_enabled'))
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

    def test_configuration_does_not_write_on_import_or_load(self):
        with tempfile.TemporaryDirectory() as directory:
            path = Path(directory) / 'missing.json'
            ConfigManager(path)
            self.assertFalse(path.exists())


if __name__ == '__main__':
    unittest.main()
