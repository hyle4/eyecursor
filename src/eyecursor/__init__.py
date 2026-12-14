# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Eyecursor Sonar: quiet gaze targeting with deliberate confirmation.

This package must stay importable with the standard library alone: the desktop
helper and the ``eyecursor-ctl`` switch entry point import it under the system
Python, without the application's virtual environment. ``__version__`` is
resolved lazily so that the switch entry point stays fast.
"""

__all__ = ['__version__']


def __getattr__(name: str) -> str:
    if name != '__version__':
        raise AttributeError(f'module {__name__!r} has no attribute {name!r}')
    from importlib.metadata import PackageNotFoundError, version

    try:
        return version('eyecursor-sonar')
    except PackageNotFoundError:  # Running from a source tree that is not installed.
        return '0.0.0+unknown'
