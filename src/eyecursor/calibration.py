"""Short calibration and independent quality validation; profiles contain numbers only."""

import hashlib
import json
import os
import tempfile
from dataclasses import dataclass
from pathlib import Path

from eyecursor import paths

TRAIN_POINTS = ((0.5, 0.5), (0.15, 0.15), (0.85, 0.15), (0.85, 0.85), (0.15, 0.85))
CHECK_POINTS = ((0.5, 0.15), (0.85, 0.5), (0.5, 0.85), (0.15, 0.5))


@dataclass
class CalibrationProgress:
    phase: str
    point: tuple[float, float]
    completed: int
    total: int = 9
    samples: int = 0
    message: str = 'Look comfortably toward the marker'


class CalibrationSession:
    def __init__(self, width, height):
        self.width, self.height = width, height
        self.index = 0
        self.features, self.labels, self.errors = [], [], []
        self.count = 0
        self.settle_until = None
        self.point_started = None
        self.paused = False
        self.failed = False
        self.complete = False

    @property
    def point(self):
        points = TRAIN_POINTS + CHECK_POINTS
        x, y = points[min(self.index, len(points) - 1)]
        return (
            max(60, min(self.width - 60, x * self.width)),
            max(130, min(self.height - 100, y * self.height)),
        )

    def progress(self, message=None):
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

    def collect(self, features, prediction, now, blink=False):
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

    def set_paused(self, value, now):
        self.paused = value
        self.point_started = now
        self.settle_until = now + 0.18


def profile_path(identity, directory=None):
    root = Path(directory) if directory else paths.profiles_dir()
    digest = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()[:24]
    return root / f'{digest}.json'


def write_profile(path, data):
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True)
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
