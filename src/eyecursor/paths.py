# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Filesystem locations shared by every Eyecursor process.

Locations follow the XDG Base Directory specification. This module uses the
standard library only, because the system-Python desktop helper and the
``eyecursor-ctl`` switch entry point import it. Every function is pure: none
creates a directory. Callers create what they need, and private directories
go through :func:`ensure_private_dir`.
"""

from __future__ import annotations

import os
import stat
import sys
import tempfile
from pathlib import Path

APP = 'eyecursor'
SYSTEM_PYTHON = '/usr/bin/python3'


def _xdg(variable: str, fallback: str) -> Path:
    value = os.environ.get(variable, '')
    # The specification requires absolute paths; relative values are ignored.
    base = Path(value) if value and os.path.isabs(value) else Path.home() / fallback
    return base / APP


def config_dir() -> Path:
    """User settings: ``$XDG_CONFIG_HOME/eyecursor``."""
    return _xdg('XDG_CONFIG_HOME', '.config')


def state_dir() -> Path:
    """Persistent state such as calibration profiles and logs: ``$XDG_STATE_HOME/eyecursor``."""
    return _xdg('XDG_STATE_HOME', '.local/state')


def cache_dir() -> Path:
    """Disposable files: ``$XDG_CACHE_HOME/eyecursor``."""
    return _xdg('XDG_CACHE_HOME', '.cache')


def runtime_dir() -> Path:
    """Sockets: ``$XDG_RUNTIME_DIR/eyecursor``, else a per-user temporary directory."""
    value = os.environ.get('XDG_RUNTIME_DIR', '')
    if value and os.path.isabs(value):
        return Path(value) / APP
    return Path(tempfile.gettempdir()) / f'{APP}-{os.getuid()}'


def settings_path() -> Path:
    return config_dir() / 'settings.json'


def profiles_dir() -> Path:
    return state_dir() / 'profiles'


def socket_path() -> Path:
    return runtime_dir() / 'control.sock'


def log_path() -> Path:
    return state_dir() / 'launch.log'


def package_dir() -> Path:
    """Directory of the installed ``eyecursor`` package."""
    return Path(__file__).resolve().parent


def package_parent() -> Path:
    """Directory to put on ``PYTHONPATH`` so another interpreter can import ``eyecursor``."""
    return package_dir().parent


def icon_path() -> Path:
    return package_dir() / 'assets' / 'eyecursor.svg'


def source_root() -> Path | None:
    """Repository root when running from a source checkout, otherwise ``None``."""
    parent = package_parent()
    root = parent.parent
    if parent.name == 'src' and (root / 'pyproject.toml').is_file():
        return root
    return None


def legacy_settings_path() -> Path | None:
    """Settings location used by v0.2 checkouts (``<checkout>/config/settings.json``)."""
    root = source_root()
    return root / 'config' / 'settings.json' if root else None


def _inside(path: Path, parent: Path) -> bool:
    try:
        path.resolve().relative_to(parent.resolve())
    except (OSError, ValueError):
        return False
    return True


def system_python() -> str:
    """Interpreter for the desktop helper, which needs the distribution's PyGObject.

    Order: ``$EYECURSOR_SYSTEM_PYTHON``, then ``/usr/bin/python3``, then the first
    ``python3`` on ``PATH`` that does not belong to the running virtual environment.
    """
    override = os.environ.get('EYECURSOR_SYSTEM_PYTHON', '')
    if override:
        return override
    if os.access(SYSTEM_PYTHON, os.X_OK):
        return SYSTEM_PYTHON
    prefix = Path(sys.prefix)
    for directory in os.environ.get('PATH', os.defpath).split(os.pathsep):
        if not directory or _inside(Path(directory), prefix):
            continue
        candidate = Path(directory) / 'python3'
        if candidate.is_file() and os.access(candidate, os.X_OK):
            return str(candidate)
    return SYSTEM_PYTHON


def ensure_private_dir(path: Path) -> Path:
    """Create ``path`` (mode 0700) if needed and verify that only the current user can use it."""
    path.mkdir(parents=True, exist_ok=True, mode=0o700)
    info = path.lstat()
    if not stat.S_ISDIR(info.st_mode):
        raise PermissionError(f'{path} is not a directory')
    if info.st_uid != os.getuid() or info.st_mode & 0o077:
        raise PermissionError(f'{path} must be owned by you and have mode 700')
    return path
