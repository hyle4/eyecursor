"""Eyecursor Sonar: quiet gaze targeting with deliberate confirmation.

This package must stay importable with the standard library alone: the desktop
helper and the ``eyecursor-ctl`` switch entry point import it under the system
Python, without the application's virtual environment.
"""

from importlib.metadata import PackageNotFoundError, version

try:
    __version__ = version('eyecursor-sonar')
except PackageNotFoundError:  # Running from a source tree that is not installed.
    __version__ = '0.0.0+unknown'

__all__ = ['__version__']
