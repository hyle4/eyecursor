# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Validated settings with legacy migration and atomic persistence."""

import json
import math
import os
import re
import tempfile
from pathlib import Path
from typing import Any

from eyecursor import paths

DEFAULT_CONFIG_PATH = paths.settings_path()
DEFAULTS: dict[str, Any] = {
    'camera_index': 0,
    'smoothing_min_cutoff': 4.0,
    'smoothing_beta': 0.5,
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
RANGES: dict[str, tuple[float, float]] = {
    'camera_index': (0, 16),
    'smoothing_min_cutoff': (0.01, 12),
    'smoothing_beta': (0, 5),
    'acquisition_ms': (80, 600),
    'hysteresis_ms': (60, 400),
    'sample_age_ms': (50, 200),
    'acquisition_radius': (48, 160),
}
RANGES['scroll_interval_ms'] = (200, 1000)


class ConfigManager:
    """Settings store.

    ``ConfigManager()`` uses the XDG settings file. When that file does not exist yet but a v0.2
    checkout wrote ``config/settings.json``, the legacy file is loaded instead. Loading never
    writes; the first :meth:`save` creates the XDG file.
    """

    def __init__(self, config_path: str | os.PathLike[str] | None = None) -> None:
        self.config_path = Path(paths.settings_path() if config_path is None else config_path)
        self.settings: dict[str, Any] = dict(DEFAULTS)
        self.warning = ''
        self.migrated_from: Path | None = None
        self.load()

    def _source(self) -> Path:
        """File to read: the settings file, or the legacy file for an unmigrated default path."""
        if not self.config_path.exists() and self.config_path == paths.settings_path():
            legacy = paths.legacy_settings_path()
            if legacy is not None and legacy.is_file():
                self.migrated_from = legacy
                return legacy
        return self.config_path

    def load(self) -> None:
        self.migrated_from = None
        source = self._source()
        try:
            data = json.loads(source.read_text()) if source.exists() else {}
            if not isinstance(data, dict):
                raise ValueError('Settings must be an object')
            if data and 'acquisition_ms' not in data:
                data['smoothing_min_cutoff'] = DEFAULTS['smoothing_min_cutoff']
                self.warning = 'Legacy cursor settings migrated for sonar'
            for key, value in data.items():
                if key in DEFAULTS:  # unknown and retired keys are dropped
                    try:
                        self.set(key, value)
                    except ValueError:
                        self.warning = f'Invalid {key}; using default'
        except RecursionError:
            self.warning = 'Settings could not be loaded: nested too deeply'
        except (OSError, ValueError) as exc:
            self.warning = f'Settings could not be loaded: {exc}'

    def get(self, key: str, default: Any = None) -> Any:
        return self.settings.get(key, default)

    def set(self, key: str, value: Any) -> None:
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

    def save(self) -> None:
        """Write the settings atomically with mode 0600, creating a private (0700) directory."""
        parent = self.config_path.parent
        parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        descriptor, name = tempfile.mkstemp(dir=parent, prefix='.settings-')
        try:
            with os.fdopen(descriptor, 'w') as stream:
                os.fchmod(stream.fileno(), 0o600)
                json.dump(self.settings, stream, indent=2, allow_nan=False)
                stream.write('\n')
                stream.flush()
                os.fsync(stream.fileno())
            os.replace(name, self.config_path)
        finally:
            if os.path.exists(name):
                os.unlink(name)
