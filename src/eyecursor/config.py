"""Validated settings with legacy migration and atomic persistence."""

import json
import math
import os
import re
import tempfile
from pathlib import Path

from eyecursor import paths

DEFAULT_CONFIG_PATH = paths.settings_path()
DEFAULTS = {
    'camera_index': 0,
    'smoothing_min_cutoff': 4.0,
    'smoothing_beta': 0.5,
    'dwell_time_seconds': 1.5,
    'dwell_drift_tolerance': 30.0,
    'acquisition_ms': 180,
    'hysteresis_ms': 120,
    'sample_age_ms': 150,
    'acquisition_radius': 80,
    'reduced_motion': True,
    'high_contrast': False,
    'scroll_interval_ms': 350,
    'theme': 'system',
    'trigger_key': 'F8',
    'actuation_enabled': False,
    'show_diagnostics': False,
}
RANGES = {
    'camera_index': (0, 16),
    'smoothing_min_cutoff': (0.01, 12),
    'smoothing_beta': (0, 5),
    'dwell_time_seconds': (0.3, 10),
    'dwell_drift_tolerance': (1, 200),
    'acquisition_ms': (80, 600),
    'hysteresis_ms': (60, 400),
    'sample_age_ms': (50, 200),
    'acquisition_radius': (48, 160),
}
RANGES['scroll_interval_ms'] = (200, 1000)


class ConfigManager:
    def __init__(self, config_path=DEFAULT_CONFIG_PATH):
        self.config_path = Path(config_path)
        self.settings = dict(DEFAULTS)
        self.warning = ''
        self.load()

    def load(self):
        try:
            data = json.loads(self.config_path.read_text()) if self.config_path.exists() else {}
            if not isinstance(data, dict):
                raise ValueError('Settings must be an object')
            if 'dwell_time_sec' in data and 'dwell_time_seconds' not in data:
                data['dwell_time_seconds'] = data['dwell_time_sec']
            if data and 'acquisition_ms' not in data:
                data['smoothing_min_cutoff'] = DEFAULTS['smoothing_min_cutoff']
                self.warning = 'Legacy cursor settings migrated for sonar'
            for key, value in data.items():
                if key in DEFAULTS:
                    try:
                        self.set(key, value)
                    except ValueError:
                        self.warning = f'Invalid {key}; using default'
        except (OSError, ValueError) as exc:
            self.warning = f'Settings could not be loaded: {exc}'

    def get(self, key, default=None):
        return self.settings.get('dwell_time_seconds' if key == 'dwell_time_sec' else key, default)

    def set(self, key, value):
        if key not in DEFAULTS:
            raise ValueError(f'Unknown setting: {key}')
        if key in RANGES:
            low, high = RANGES[key]
            if (
                isinstance(value, bool)
                or not isinstance(value, (int, float))
                or not math.isfinite(value)
                or not low <= value <= high
            ):
                raise ValueError(f'{key} must be between {low} and {high}')
            if isinstance(DEFAULTS[key], int):
                if value != int(value):
                    raise ValueError(f'{key} must be an integer')
                value = int(value)
        elif isinstance(DEFAULTS[key], bool) and not isinstance(value, bool):
            raise ValueError(f'{key} must be true or false')
        elif key == 'theme' and value not in ('system', 'light', 'dark'):
            raise ValueError('Unknown theme')
        elif key == 'trigger_key' and (
            not isinstance(value, str) or not re.fullmatch(r'[A-Za-z0-9_]+', value)
        ):
            raise ValueError('Trigger must be a single keyboard keysym')
        self.settings[key] = value

    def save(self):
        self.config_path.parent.mkdir(parents=True, exist_ok=True)
        descriptor, path = tempfile.mkstemp(dir=self.config_path.parent, prefix='.settings-')
        try:
            with os.fdopen(descriptor, 'w') as stream:
                json.dump(self.settings, stream, indent=2, allow_nan=False)
                stream.write('\n')
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(path, self.config_path)
        finally:
            if os.path.exists(path):
                os.unlink(path)
