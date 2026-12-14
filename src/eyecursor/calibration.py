# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Short calibration and independent quality validation; profiles contain numbers only."""

import hashlib
import json
import os
import re
import stat
import tempfile
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any

from eyecursor import paths

PROFILE_MAX_AGE = 7 * 86400
PROFILE_NAME = re.compile(r'[0-9a-f]{24}\.(json|invalid)')

TRAIN_POINTS = ((0.5, 0.5), (0.15, 0.15), (0.85, 0.15), (0.85, 0.85), (0.15, 0.85))
CHECK_POINTS = ((0.5, 0.15), (0.85, 0.5), (0.5, 0.85), (0.15, 0.5))


@dataclass
class CalibrationProgress:
    """Progress snapshot sent to the calibration overlay."""

    phase: str
    point: tuple[float, float]
    completed: int
    total: int = 9
    samples: int = 0
    message: str = 'Look comfortably toward the marker'


class CalibrationSession:
    """Nine-point sequence: five training points, then four held-out validation points."""

    def __init__(self, width: float, height: float) -> None:
        self.width, self.height = width, height
        self.index = 0
        self.features: list[Any] = []
        self.labels: list[tuple[float, float]] = []
        self.errors: list[tuple[float, float]] = []
        self.count = 0
        self.settle_until: float | None = None
        self.point_started: float | None = None
        self.paused = False
        self.failed = False
        self.complete = False

    @property
    def point(self) -> tuple[float, float]:
        points = TRAIN_POINTS + CHECK_POINTS
        x, y = points[min(self.index, len(points) - 1)]
        return (
            max(60, min(self.width - 60, x * self.width)),
            max(130, min(self.height - 100, y * self.height)),
        )

    def progress(self, message: str | None = None) -> CalibrationProgress:
        return CalibrationProgress(
            'Validating' if self.index >= 5 else 'Calibrating',
            self.point,
            self.index,
            samples=self.count,
            message=message
            or (
                'Paused · Space to resume' if self.paused else 'Look comfortably toward the marker'
            ),
        )

    def collect(
        self, features: Any, prediction: Any, now: float, blink: bool = False
    ) -> str | None:
        if self.complete or self.failed or self.paused:
            return None
        if self.point_started is None:
            self.point_started = now
        if now - self.point_started > 15:
            self.failed = True
            return 'timeout'
        if blink or features is None:
            self.settle_until = now + 0.18
            return None
        if self.settle_until is None:
            self.settle_until = now + 0.18
        if now < self.settle_until:
            return None
        if self.index < 5:
            self.features.append(features.copy())
            self.labels.append(self.point)
        elif prediction is not None:
            self.errors.append(
                (float(prediction[0] - self.point[0]), float(prediction[1] - self.point[1]))
            )
        else:
            return None
        self.count += 1
        needed = 30 if self.index < 5 else 20
        if self.count < needed:
            return None
        self.index += 1
        self.count = 0
        self.point_started = now
        self.settle_until = now + 0.18
        if self.index == 5:
            return 'fit'
        if self.index == 9:
            self.complete = True
            return 'validate'
        return 'advance'

    def set_paused(self, value: bool, now: float) -> None:
        self.paused = value
        self.point_started = now
        self.settle_until = now + 0.18


def profile_path(identity: dict[str, Any], directory: str | Path | None = None) -> Path:
    """Profile file for one camera, capture mode and display identity."""
    root = Path(directory) if directory else paths.profiles_dir()
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:24]
    return root / f'{digest}.json'


def _private_directory(directory: Path) -> Path:
    """Create a 0700 profile directory, tightening one that an older version left open."""
    try:
        info = directory.lstat()
    except FileNotFoundError:
        return paths.ensure_private_dir(directory)
    if stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid() and info.st_mode & 0o077:
        directory.chmod(0o700)
    return paths.ensure_private_dir(directory)


def write_profile(path: str | Path, data: dict[str, Any]) -> None:
    """Atomically write a 0600 profile into a private directory; raises OSError on failure."""
    path = Path(path)
    _private_directory(path.parent)
    descriptor, temporary = tempfile.mkstemp(dir=path.parent, prefix='.profile-')
    try:
        with os.fdopen(descriptor, 'w') as stream:
            json.dump(data, stream, allow_nan=False)
            stream.flush()
            os.fsync(stream.fileno())
        os.replace(temporary, path)
    finally:
        if os.path.exists(temporary):
            os.unlink(temporary)


def quarantine_profile(path: str | Path, delete: bool = False) -> bool:
    """Take an unusable profile out of service: delete it, or rename it to ``<name>.invalid``."""
    path = Path(path)
    try:
        if delete:
            path.unlink()
        else:
            os.replace(path, path.with_suffix('.invalid'))
    except FileNotFoundError:
        return False
    except OSError:
        try:
            path.unlink()
        except OSError:
            return False
    return True


def prune_profiles(directory: str | Path | None = None, now: float | None = None) -> int:
    """Delete profile and quarantine files older than the profile lifetime; returns the count."""
    root = Path(directory) if directory else paths.profiles_dir()
    cutoff = (time.time() if now is None else now) - PROFILE_MAX_AGE
    removed = 0
    try:
        entries = list(root.iterdir())
    except OSError:
        return 0
    for entry in entries:
        try:
            if PROFILE_NAME.fullmatch(entry.name) and entry.lstat().st_mtime < cutoff:
                entry.unlink()
                removed += 1
        except OSError:
            continue
    return removed
