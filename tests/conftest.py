# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Session-wide test isolation and automatic markers.

The environment is prepared at import time, not in a fixture: ``eyecursor.bridge`` and
``eyecursor.config`` compute their default paths when they are first imported, which happens during
collection. Nothing a test does can reach the real home directory or the real runtime socket.
"""

import os
import shutil
import tempfile
from pathlib import Path

import pytest

# Qt, Matplotlib: defaults only, so a developer can still override them explicitly.
os.environ.setdefault('QT_QPA_PLATFORM', 'offscreen')
os.environ.setdefault('QT_QPA_PLATFORMTHEME', '')
os.environ.setdefault('QT_STYLE_OVERRIDE', 'Fusion')
os.environ.setdefault('MPLBACKEND', 'Agg')

# A short path: a Unix socket address holds at most 107 bytes.
_SESSION_ROOT = Path(tempfile.mkdtemp(prefix='ec-'))
for _variable, _name in (
    ('XDG_CONFIG_HOME', 'config'),
    ('XDG_STATE_HOME', 'state'),
    ('XDG_CACHE_HOME', 'cache'),
    ('XDG_RUNTIME_DIR', 'run'),
):
    _directory = _SESSION_ROOT / _name
    _directory.mkdir(mode=0o700)
    _directory.chmod(0o700)
    os.environ[_variable] = str(_directory)
# The compositor socket of a developer's live session must never be found by a test.
os.environ.pop('HYPRLAND_INSTANCE_SIGNATURE', None)

# Hypothesis keeps a constants cache in ./.hypothesis even without an example database.
os.environ.setdefault('HYPOTHESIS_STORAGE_DIRECTORY', str(_SESSION_ROOT / 'hypothesis'))

try:
    from hypothesis import HealthCheck, settings
except ImportError:  # hypothesis is a dev dependency; plain runs do not need it.
    pass
else:
    # No example database: it would create .hypothesis/ in the repository. Derandomized runs are
    # reproducible; set HYPOTHESIS_PROFILE=explore to search with fresh randomness.
    settings.register_profile(
        'eyecursor',
        database=None,
        derandomize=True,
        deadline=None,
        max_examples=100,
        suppress_health_check=[HealthCheck.too_slow],
    )
    settings.register_profile(
        'explore',
        database=None,
        derandomize=False,
        deadline=None,
        max_examples=1000,
        suppress_health_check=[HealthCheck.too_slow],
    )
    settings.load_profile(os.environ.get('HYPOTHESIS_PROFILE', 'eyecursor'))

# Modules whose tests need a Qt platform plugin (offscreen is enough). Decided by what the module
# imports, not by grep: test_ctl and test_sonar_paint only mention PySide6 inside strings.
GUI_MODULES = frozenset(
    {
        'test_controller.py',
        'test_desktop_link.py',
        'test_main_cli.py',
        'test_presenter.py',
        'test_tracker_process.py',
        'test_ui_calibration.py',
    }
)
# (module, class) pairs that load the real MediaPipe / EyeGestures models.
VISION_CLASSES = frozenset({('test_tracker.py', 'VisionAdapterTests')})


def pytest_collection_modifyitems(config: pytest.Config, items: list[pytest.Item]) -> None:
    """Apply ``gui`` and ``vision`` by module and class so the suites can be partitioned."""
    for item in items:
        module = Path(str(item.fspath)).name
        if module in GUI_MODULES:
            item.add_marker(pytest.mark.gui)
        cls = getattr(item, 'cls', None)
        if cls is not None and (module, cls.__name__) in VISION_CLASSES:
            item.add_marker(pytest.mark.vision)


def pytest_sessionfinish(session: pytest.Session, exitstatus: int) -> None:
    shutil.rmtree(_SESSION_ROOT, ignore_errors=True)
