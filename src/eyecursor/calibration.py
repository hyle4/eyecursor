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


# Seconds to wait after a marker moves before sampling: saccade latency (about 0.2 s) plus up to
# two frames of camera latency at the 10-15 fps that many laptop cameras fall back to indoors.
SETTLE_SECONDS = 0.6
# After a blink the lids and iris landmarks need a moment to stabilise again.
BLINK_SETTLE_SECONDS = 0.25
TRAIN_SAMPLES = 30
CHECK_SAMPLES = 20
# Training samples are averaged in blocks so per-frame landmark noise does not shrink the fitted
# mapping toward the screen centre (regression dilution).
BLOCK = 5
# Head offset (as a fraction of the frame) that counts as moving the head during calibration.
HEAD_MOTION_LIMIT = 0.03


def robust_blocks(samples: list[Any], block: int = BLOCK) -> list[Any]:
    """Drop samples whose iris features are outliers for this point, then average in blocks."""
    import numpy as np

    data = np.asarray(samples, dtype=float)
    if data.ndim != 2 or len(data) == 0:
        return [np.asarray(sample, dtype=float) for sample in samples]
    iris = data[:, : min(4, data.shape[1])]
    median = np.median(iris, axis=0)
    spread = 1.4826 * np.median(np.abs(iris - median), axis=0) + 1e-6
    keep = data[(np.abs(iris - median) <= 3 * spread).all(axis=1)]
    if len(keep) < block:
        keep = data
    return [keep[i : i + block].mean(axis=0) for i in range(0, len(keep) - block + 1, block)]


def calibration_advice(
    *, fps: float, brightness: float | None, lost_fraction: float, head_motion: float
) -> str:
    """Plain advice for a failed calibration, from aggregate measurements only."""
    hints = []
    if head_motion > HEAD_MOTION_LIMIT:
        hints.append('keep your head still and move only your eyes')
    if lost_fraction > 0.25:
        hints.append('your eyes were often not found; face the camera and avoid glare on glasses')
    if brightness is not None and brightness < 60:
        hints.append('the image is dark; add light in front of you')
    if 0 < fps < 20:
        hints.append(f'the camera ran at {fps:.0f} fps; more light on your face lets it run faster')
    if not hints:
        hints.append(
            'sit 50 to 70 cm from the screen, keep your head still and look at the centre '
            'of each marker'
        )
    text = '; '.join(hints)
    return text[0].upper() + text[1:] + '.'


class CalibrationSession:
    """Nine-point sequence: five training points, then four held-out validation points.

    Training samples are filtered for outliers and block-averaged per point. Validation
    measures the gaze the way Sonar receives it: through ``smoother`` when one is given.
    """

    def __init__(self, width: float, height: float, smoother: Any = None) -> None:
        self.width, self.height = width, height
        self.smoother = smoother
        self.index = 0
        self.features: list[Any] = []
        self.labels: list[tuple[float, float]] = []
        self.errors: list[tuple[float, float]] = []
        self.count = 0
        self._point_samples: list[Any] = []
        self.settle_until: float | None = None
        self.point_started: float | None = None
        self.paused = False
        self.failed = False
        self.complete = False
        self.frames = 0
        self.lost = 0
        self.first_frame: float | None = None
        self.last_frame: float | None = None
        self._heads: list[tuple[float, float]] = []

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

    def advice(self, brightness: float | None = None) -> str:
        """What most likely limited accuracy in this session, as plain advice."""
        elapsed = (self.last_frame or 0) - (self.first_frame or 0)
        fps = (self.frames - 1) / elapsed if self.frames > 1 and elapsed > 0 else 0.0
        motion = 0.0
        if len(self._heads) > 1:
            import numpy as np

            motion = float(np.asarray(self._heads).std(axis=0).max())
        return calibration_advice(
            fps=fps,
            brightness=brightness,
            lost_fraction=self.lost / self.frames if self.frames else 0.0,
            head_motion=motion,
        )

    def _settle(self, now: float, seconds: float = SETTLE_SECONDS) -> None:
        # A blink never shortens a longer wait that is already running.
        self.settle_until = max(self.settle_until or now, now + seconds)
        if self.smoother is not None:
            self.smoother.reset()

    def collect(
        self, features: Any, prediction: Any, now: float, blink: bool = False
    ) -> str | None:
        if self.complete or self.failed or self.paused:
            return None
        self.frames += 1
        self.first_frame = now if self.first_frame is None else self.first_frame
        self.last_frame = now
        if self.point_started is None:
            self.point_started = now
        if now - self.point_started > 15:
            self.failed = True
            return 'timeout'
        if blink or features is None:
            self.lost += 1
            self._settle(now, BLINK_SETTLE_SECONDS)
            return None
        if self.settle_until is None:
            self._settle(now)
        if len(features) >= 6:
            self._heads.append((float(features[4]), float(features[5])))
        if self.index >= 5 and prediction is not None and self.smoother is not None:
            # Feed the smoother while settling too, so it has converged when sampling starts.
            prediction = self.smoother.update(now, (float(prediction[0]), float(prediction[1])))
        if self.settle_until is not None and now < self.settle_until:
            return None
        if self.index < 5:
            self._point_samples.append(features.copy())
        elif prediction is not None:
            self.errors.append(
                (float(prediction[0] - self.point[0]), float(prediction[1] - self.point[1]))
            )
        else:
            return None
        self.count += 1
        needed = TRAIN_SAMPLES if self.index < 5 else CHECK_SAMPLES
        if self.count < needed:
            return None
        if self.index < 5:
            blocks = robust_blocks(self._point_samples)
            self.features.extend(blocks)
            self.labels.extend([self.point] * len(blocks))
            self._point_samples = []
        self.index += 1
        self.count = 0
        self.point_started = now
        self._settle(now)
        if self.index == 5:
            return 'fit'
        if self.index == 9:
            self.complete = True
            return 'validate'
        return 'advance'

    def set_paused(self, value: bool, now: float) -> None:
        self.paused = value
        self.point_started = now
        self._settle(now)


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
