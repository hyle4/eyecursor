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

# A 3 x 3 grid, visited centre first then around the edge. Five corner-and-centre markers
# cannot determine a six-feature gaze model: real iris features couple the axes (where the
# iris sits horizontally depends on whether you look up or down).
TRAIN_POINTS = (
    (0.5, 0.5),
    (0.15, 0.15),
    (0.5, 0.15),
    (0.85, 0.15),
    (0.85, 0.5),
    (0.85, 0.85),
    (0.5, 0.85),
    (0.15, 0.85),
    (0.15, 0.5),
)
# After the grid, the head step: eyes stay on the centre marker while the head turns a little.
# Turning the head moves the eyes within it, so these samples teach the model how much head
# rotation and position move the gaze; without them it attributes the turn to the eyes.
HEAD_POINT = (0.5, 0.5)
HEAD_STEP = len(TRAIN_POINTS)
LOOK_MESSAGE = 'Look comfortably toward the marker'
HEAD_MESSAGE = 'Keep your eyes on the dot and slowly turn your head to the {}'
# The head step asks for each direction in turn and moves on once the head has turned this far
# from where the step began (about 4 degrees) or after HEAD_DIRECTION_SECONDS.
HEAD_DIRECTIONS = (('left', 10, -1.0), ('right', 10, 1.0), ('up', 11, -1.0), ('down', 11, 1.0))
HEAD_TURN = 0.07
HEAD_DIRECTION_SECONDS = 3.0
# Held out, between grid markers and near each edge, so validation covers the edges too.
CHECK_POINTS = ((0.33, 0.15), (0.85, 0.33), (0.67, 0.85), (0.15, 0.67))
TRAINING = HEAD_STEP + 1
TOTAL = TRAINING + len(CHECK_POINTS)


@dataclass
class CalibrationProgress:
    """Progress snapshot sent to the calibration overlay."""

    phase: str
    point: tuple[float, float]
    completed: int
    total: int = TOTAL
    samples: int = 0
    message: str = LOOK_MESSAGE


# Seconds to wait after a marker moves before sampling: saccade latency (about 0.2 s) plus up to
# two frames of camera latency at the 10-15 fps that many laptop cameras fall back to indoors.
SETTLE_SECONDS = 0.6
# After a blink the lids and iris landmarks need a moment to stabilise again.
BLINK_SETTLE_SECONDS = 0.25
# Fewer frames per marker keep calibration short, which limits head drift (the larger error).
TRAIN_SAMPLES = 20
CHECK_SAMPLES = 20
# Training samples are averaged in blocks so per-frame landmark noise does not shrink the fitted
# mapping toward the screen centre (regression dilution).
BLOCK = 5
# The head step needs at least this many frames; its samples are averaged in shorter blocks
# because the head keeps moving.
HEAD_SAMPLES = 30
HEAD_BLOCK = 3
# Head offset (as a fraction of the frame) that counts as moving the head during calibration:
# frame-to-frame spread, or drift between the first and last markers.
HEAD_MOTION_LIMIT = 0.03
HEAD_DRIFT_LIMIT = 0.04
# Head box: the gaze model maps eye-in-head measurements to the screen, so every sample must
# come from the same head pose. The first REFERENCE_SAMPLES valid frames set the pose; later
# frames outside the box are not used and the overlay says which way to move back. A head
# offset of 0.01 of the frame moved gaze by about 20 px in real calibrations.
REFERENCE_SAMPLES = 10
HEAD_BOX = 0.02
DISTANCE_BOX = 0.05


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
    """A nine-point training grid, the head step, then four held-out validation points.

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
        self.raw_errors: list[tuple[float, float]] = []
        self.check_features: list[Any] = []
        self.check_times: list[float] = []
        self.reference: Any = None
        self._reference_samples: list[Any] = []
        self.hint: str | None = None
        self.out_of_box = 0
        self.head_rows: list[Any] = []
        self._head_start: Any = None
        self._direction = 0
        self._direction_started: float | None = None

    @property
    def point(self) -> tuple[float, float]:
        points = (*TRAIN_POINTS, HEAD_POINT, *CHECK_POINTS)
        x, y = points[min(self.index, len(points) - 1)]
        return (
            max(60, min(self.width - 60, x * self.width)),
            max(130, min(self.height - 100, y * self.height)),
        )

    def progress(self, message: str | None = None) -> CalibrationProgress:
        return CalibrationProgress(
            'Validating' if self.index >= TRAINING else 'Calibrating',
            self.point,
            self.index,
            samples=self.count,
            message=message or self._message(),
        )

    def _message(self) -> str:
        if self.paused:
            return 'Paused · Space to resume'
        if self.hint:
            return self.hint
        if self.index != HEAD_STEP:
            return LOOK_MESSAGE
        direction = HEAD_DIRECTIONS[min(self._direction, len(HEAD_DIRECTIONS) - 1)][0]
        return HEAD_MESSAGE.format(direction)

    def advice(self, brightness: float | None = None) -> str:
        """What most likely limited accuracy in this session, as plain advice."""
        elapsed = (self.last_frame or 0) - (self.first_frame or 0)
        fps = (self.frames - 1) / elapsed if self.frames > 1 and elapsed > 0 else 0.0
        motion = 0.0
        if len(self._heads) > 1:
            import numpy as np

            heads = np.asarray(self._heads)
            motion = float(heads.std(axis=0).max())
            # Slow drift (leaning or sinking) matters even when the spread stays small.
            edge = max(1, len(heads) // 10)
            drift = float(np.abs(heads[-edge:].mean(axis=0) - heads[:edge].mean(axis=0)).max())
            if drift > HEAD_DRIFT_LIMIT:
                motion = max(motion, HEAD_MOTION_LIMIT * 2)
        if self.out_of_box > max(10, self.frames // 4):
            motion = max(motion, HEAD_MOTION_LIMIT * 2)
        return calibration_advice(
            fps=fps,
            brightness=brightness,
            lost_fraction=self.lost / self.frames if self.frames else 0.0,
            head_motion=motion,
        )

    def report(self) -> dict[str, Any]:
        """Aggregate numbers describing this session, for an opt-in diagnostic report."""
        import numpy as np

        def summary(values: list[Any]) -> dict[str, Any]:
            data = np.asarray(values, dtype=float)
            if data.size == 0:
                return {}
            return {
                'mean': np.round(data.mean(axis=0), 4).tolist(),
                'std': np.round(data.std(axis=0), 4).tolist(),
                'n': len(data),
            }

        grid = len(self.features) - len(self.head_rows)
        grid_features, grid_labels = self.features[:grid], self.labels[:grid]
        training = [
            {
                'point': [round(v) for v in label],
                **summary(
                    [f for f, lab in zip(grid_features, grid_labels, strict=True) if lab == label]
                ),
            }
            for label in dict.fromkeys(grid_labels)
        ]
        checks = []
        for index, (x, y) in enumerate(CHECK_POINTS):
            point = (
                max(60, min(self.width - 60, x * self.width)),
                max(130, min(self.height - 100, y * self.height)),
            )
            window = slice(index * CHECK_SAMPLES, (index + 1) * CHECK_SAMPLES)
            checks.append(
                {
                    'point': [round(v) for v in point],
                    'features': summary(self.check_features[window]),
                    'smoothed_error': summary(self.errors[window]),
                    'raw_error': summary(self.raw_errors[window]),
                    # Seconds and pixel offsets from the marker, for filter evaluation.
                    'trace': [
                        [round(t - self.check_times[window][0], 3), round(dx, 1), round(dy, 1)]
                        for t, (dx, dy) in zip(
                            self.check_times[window], self.raw_errors[window], strict=True
                        )
                    ],
                }
            )
        elapsed = (self.last_frame or 0) - (self.first_frame or 0)
        return {
            'screen': [self.width, self.height],
            'fps': round((self.frames - 1) / elapsed, 1) if self.frames > 1 and elapsed else 0,
            'frames': self.frames,
            'lost': self.lost,
            'head_motion_std': summary(self._heads).get('std'),
            'training': training,
            'head_step': {
                **summary(self.head_rows),
                'range': np.round(np.ptp(np.asarray(self.head_rows), axis=0), 4).tolist()
                if self.head_rows
                else [],
            },
            'checks': checks,
        }

    def _inside_head_box(self, features: Any) -> bool:
        """Track the reference head pose; False (with a hint) while the head is away from it."""
        if len(features) < 8:
            return True
        pose = [float(v) for v in features[4:8]]
        if self.reference is None:
            self._reference_samples.append(pose)
            if len(self._reference_samples) >= REFERENCE_SAMPLES:
                count = len(self._reference_samples)
                columns = zip(*self._reference_samples, strict=True)
                self.reference = [sum(column) / count for column in columns]
            return True
        dx, dy = pose[0] - self.reference[0], pose[1] - self.reference[1]
        distance = (pose[2] + pose[3]) / 2 - (self.reference[2] + self.reference[3]) / 2
        moves = []
        # Features come from a mirrored image: moving to your right moves the face right.
        if dy > HEAD_BOX:
            moves.append('up')
        elif dy < -HEAD_BOX:
            moves.append('down')
        if dx > HEAD_BOX:
            moves.append('left')
        elif dx < -HEAD_BOX:
            moves.append('right')
        # Scale is the starting face size over the current one: below 1 means closer.
        if distance < -DISTANCE_BOX:
            moves.append('back')
        elif distance > DISTANCE_BOX:
            moves.append('closer')
        if moves:
            self.hint = f'Move your head a little {" and ".join(moves)}, back to where you started'
            return False
        self.hint = None
        return True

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
        if self.index == HEAD_STEP:
            return self._collect_head_step(features, now)
        if len(features) >= 6:
            self._heads.append((float(features[4]), float(features[5])))
        if not self._inside_head_box(features):
            self.out_of_box += 1
            # The hint draws the eyes to the text; give them time to return to the marker.
            self._settle(now)
            return None
        raw = prediction
        if self.index >= TRAINING and prediction is not None and self.smoother is not None:
            # Feed the smoother while settling too, so it has converged when sampling starts.
            prediction = self.smoother.update(now, (float(prediction[0]), float(prediction[1])))
        if self.settle_until is not None and now < self.settle_until:
            return None
        if self.index < TRAINING:
            self._point_samples.append(features.copy())
        elif prediction is not None:
            self.errors.append(
                (float(prediction[0] - self.point[0]), float(prediction[1] - self.point[1]))
            )
            # Kept in step with ``errors`` for the opt-in diagnostic report.
            self.raw_errors.append((float(raw[0] - self.point[0]), float(raw[1] - self.point[1])))
            self.check_features.append(features.copy())
            self.check_times.append(now)
        else:
            return None
        self.count += 1
        needed = TRAIN_SAMPLES if self.index < TRAINING else CHECK_SAMPLES
        if self.count < needed:
            return None
        if self.index < TRAINING:
            blocks = robust_blocks(self._point_samples)
            self.features.extend(blocks)
            self.labels.extend([self.point] * len(blocks))
            self._point_samples = []
        return self._advance(now)

    def _collect_head_step(self, features: Any, now: float) -> str | None:
        """Samples while the head turns, one direction at a time; no head box here."""
        self.hint = None
        if self.settle_until is not None and now < self.settle_until:
            return None
        if self._direction_started is None:
            self._direction_started = now
        if self._head_start is None and len(features) >= 12:
            self._head_start = (float(features[10]), float(features[11]))
        self._point_samples.append(features.copy())
        self.count += 1
        if self._direction < len(HEAD_DIRECTIONS):
            _, column, sign = HEAD_DIRECTIONS[self._direction]
            turned = 0.0
            if self._head_start is not None:
                turned = sign * (float(features[column]) - self._head_start[column - 10])
            if turned >= HEAD_TURN or now - self._direction_started >= HEAD_DIRECTION_SECONDS:
                self._direction += 1
                self._direction_started = now
        if self._direction < len(HEAD_DIRECTIONS) or self.count < HEAD_SAMPLES:
            return None
        import numpy as np

        samples = np.asarray(self._point_samples, dtype=float)
        rows = [
            samples[i : i + HEAD_BLOCK].mean(axis=0)
            for i in range(0, len(samples) - HEAD_BLOCK + 1, HEAD_BLOCK)
        ]
        self.head_rows.extend(rows)
        self.features.extend(rows)
        self.labels.extend([self.point] * len(rows))
        self._point_samples = []
        return self._advance(now)

    def _advance(self, now: float) -> str:
        self.index += 1
        self.count = 0
        self.point_started = now
        self._settle(now)
        if self.index == TRAINING:
            return 'fit'
        if self.index == TOTAL:
            self.complete = True
            return 'validate'
        return 'advance'

    def set_paused(self, value: bool, now: float) -> None:
        self.paused = value
        self.point_started = now
        # A paused direction of the head step starts its time again.
        self._direction_started = None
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
