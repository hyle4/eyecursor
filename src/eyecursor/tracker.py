# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Version-pinned EyeGestures feature adapter with one calibrated prediction per frame.

Avoids the upstream 20-frame moving average and per-frame model-fitting threads.
Calibration fits once, then evaluates on four held-out locations.
"""

import contextlib
import json
import math
import stat
import sys
import time
from importlib.metadata import version
from pathlib import Path
from typing import Any, cast

from eyecursor.calibration import PROFILE_MAX_AGE, quarantine_profile, write_profile
from eyecursor.head_pose import HeadPose

EYEGESTURES_VERSION = '3.2.4'
MEDIAPIPE_VERSION = '0.10.21'
# Profiles are bound to the exact vision stack: a MediaPipe change moves landmarks.
# v5: head rotation and position join the iris and lid features.
ADAPTER_ID = f'eyegestures-{EYEGESTURES_VERSION}-mediapipe-{MEDIAPIPE_VERSION}-headpose-v5'
# Feature layout: iris (4), head offset (2), head scale (2), lid openness (2), head yaw and
# pitch (2), direction from the camera to the face across and down (2); angles in radians.
FEATURE_COUNT = 14
# The iris and lids measure where the eyes point within the head, standardised by their spread
# over the calibration grid.
GAZE_COLUMNS = (0, 1, 2, 3, 8, 9)
# Where you look is where the eyes point within the head, plus where the head points, plus
# where the head is: at a distance D a screen point moves by about D per radian of any of the
# three. So yaw and the direction across form one head term for the horizontal axis only, and
# pitch and down one for the vertical axis only, learned mainly from the calibration step in
# which the head turns while the eyes stay on one point.
HEAD_PAIRS = ((10, 12), (11, 13))
HEAD_SCALE = 0.05
# A head term is used only when the head moved enough to measure its effect, counting only
# movement not explained by where the user looked (turning with the gaze on the grid cannot be
# told apart from the eyes; pose noise is about 0.5 degrees per frame), and only with a
# physically plausible gain: D in logical pixels
# for a screen 40 to 90 cm away. Otherwise that axis relies on the eyes alone, as fitting pose
# noise once moved the gaze by hundreds of pixels.
HEAD_MIN_SPREAD = 0.02
HEAD_GAIN = (800.0, 8000.0)
# Real calibrations: ridge 1.0 lowered the worst held-out error in every recorded session.
RIDGE_ALPHA = 1.0
CLOCK_SKEW = 300  # seconds a profile's timestamp may lead this clock


# Sonar searches at most this far from the gaze point (sonar.py). A calibration whose
# 95th-percentile error is within it is accurate; up to REDUCED_LIMIT_PX it is accepted with
# reduced accuracy (previews sometimes land on a neighbour, which Tab or Escape corrects, and
# nothing activates without a release); beyond that it is rejected.
VALIDATION_LIMIT_PX = 160.0
REDUCED_LIMIT_PX = 240.0


def iris_features(landmarks: Any) -> list[float] | None:
    """Eye-relative iris coordinates, invariant to translation, scale, and roll."""
    if len(landmarks) < 478:
        return None
    values: list[float] = []
    for first, second, iris in ((33, 133, 468), (263, 362, 473)):
        a, b, pupil = landmarks[first], landmarks[second], landmarks[iris]
        dx, dy = float(b[0] - a[0]), float(b[1] - a[1])
        squared = dx * dx + dy * dy
        if squared < 4:
            return None
        px = float(pupil[0] - (a[0] + b[0]) / 2)
        py = float(pupil[1] - (a[1] + b[1]) / 2)
        values.extend(((px * dx + py * dy) / squared, (-px * dy + py * dx) / squared))
    return values if all(math.isfinite(v) and abs(v) <= 1 for v in values) else None


def eye_openness(landmarks: Any) -> list[float] | None:
    """Dimensionless lid opening; remains valid when the head rolls."""
    if len(landmarks) < 478:
        return None
    result: list[float] = []
    for first, second, upper, lower in ((33, 133, 159, 145), (263, 362, 386, 374)):
        a, b, u, low = (landmarks[index] for index in (first, second, upper, lower))
        width = math.hypot(float(b[0] - a[0]), float(b[1] - a[1]))
        if width < 2:
            return None
        result.append(math.hypot(float(u[0] - low[0]), float(u[1] - low[1])) / width)
    return result if all(math.isfinite(v) for v in result) else None


def vision_library() -> Any:
    """Return the EyeGestures_v3 class after checking the pinned SDK versions."""
    if version('eyeGestures') != EYEGESTURES_VERSION or version('mediapipe') != MEDIAPIPE_VERSION:
        raise RuntimeError(
            'Tracker SDK version differs from the tested adapter; reinstall project dependencies'
        )
    # MediaPipe 0.10.x imports its optional audio recorder eagerly. PortAudio
    # device enumeration can hang before any vision model is constructed.
    # The dedicated vision worker never uses audio; trigger the SDK's optional
    # ImportError fallback during this import and restore the module table afterwards.
    modules = cast('dict[str, Any]', sys.modules)
    missing = object()
    previous = modules.get('sounddevice', missing)
    modules['sounddevice'] = None
    try:
        from eyeGestures import EyeGestures_v3

        return EyeGestures_v3
    finally:
        if previous is missing:
            modules.pop('sounddevice', None)
        else:
            modules['sounddevice'] = previous


def _use_rgb_finder(gestures: Any) -> None:
    """Swap in a finder that feeds the graph the RGB image we already converted."""
    from eyeGestures.face import FaceFinder

    class RGBFaceFinder(FaceFinder):
        def find(self, image: Any) -> Any:
            # This adapter converts once; feed the graph the supplied RGB image.
            return self.mp_face_mesh.process(image)

    # Build first: a failure leaves the original finder, with its open mesh, in place.
    replacement = RGBFaceFinder(static_image_mode=False)
    previous = gestures.finder
    gestures.finder = replacement
    previous.mp_face_mesh.close()


def _build_gestures() -> Any:
    """Construct one EyeGestures instance with its single owned MediaPipe mesh."""
    gestures = vision_library()(calibration_radius=1000)
    try:
        _use_rgb_finder(gestures)
    except BaseException:
        with contextlib.suppress(Exception):
            gestures.finder.mp_face_mesh.close()
        raise
    return gestures


class ProfileError(ValueError):
    """A saved profile that must not be used; ``expired`` marks plain old age."""

    def __init__(self, message: str, expired: bool = False) -> None:
        super().__init__(message)
        self.expired = expired


class _NumericModel:
    def __init__(self, mean: Any, scale: Any, coef: Any, intercept: Any) -> None:
        self.mean, self.scale, self.coef, self.intercept = mean, scale, coef, intercept

    def predict(self, values: Any) -> Any:
        return ((values - self.mean) / self.scale) @ self.coef.T + self.intercept


class FaceTracker:
    """Per-frame gaze features and the calibrated screen-position model."""

    model: Any = None
    uncertainty: float = 80.0
    profile_problem: str | None = None
    _closed = False

    def __init__(self) -> None:
        import numpy as np

        self.np = np
        self.gestures = _build_gestures()
        self.head_pose = HeadPose()
        self.model = None
        self.uncertainty = 80.0

    def features(self, frame: Any) -> tuple[Any, bool]:
        """Feature vector and blink flag for one BGR frame; ``(None, False)`` without a face."""
        try:
            if frame is None or frame.ndim != 3 or frame.shape[2] != 3:
                return None, False
            import cv2

            rgb = cv2.flip(cv2.cvtColor(frame, cv2.COLOR_BGR2RGB), 1)
            result = self.gestures.finder.find(rgb)
            if result is None or not result.multi_face_landmarks:
                self.gestures.face.landmarks = None
                return None, False
            # EyeGestures Eye._process mutates pupil y in the face array and its
            # getLandmarks transforms the scale row as if it were an eye point.
            # Extract directly from the fresh graph result to preserve iris motion.
            width, height = frame.shape[1], frame.shape[0]
            points = self.np.asarray(
                [
                    (p.x * width, p.y * height, p.z * width)
                    for p in result.multi_face_landmarks[0].landmark
                ]
            )
            landmarks = points[:, :2]
            self.gestures.face.landmarks = landmarks
            # Every face frame feeds the pose estimate, so its reference builds during blinks.
            pose = self.head_pose.update(points, width, height)
            iris = iris_features(landmarks)
            openness = eye_openness(landmarks)
            if iris is None or openness is None:
                return None, False
            blink = bool(min(openness) < 0.10)
            offset = landmarks.min(axis=0)
            size = landmarks.max(axis=0) - offset
            if (size <= 0).any():
                return None, blink
            if not self.gestures.starting_size.any():
                self.gestures.starting_head_position = offset.reshape(1, 2)
                self.gestures.starting_size = size.reshape(1, 2)
            head = (offset - self.gestures.starting_head_position[0]) / self.np.array(
                [frame.shape[1], frame.shape[0]]
            )
            scale = self.gestures.starting_size[0] / size
            if pose is None:
                return None, blink
            features = self.np.asarray(iris + list(head) + list(scale) + openness + list(pose))
            if not self.np.isfinite(features).all():
                return None, bool(blink)
            return features, bool(blink)
        except (TypeError, ValueError, AttributeError, IndexError):
            return None, False

    def reset(self) -> None:
        """Replace the vision graph and drop the model; a failure keeps the old graph usable."""
        fresh = _build_gestures()
        previous, was_closed = self.gestures, self._closed
        self.gestures, self.model, self._closed = fresh, None, False
        self.head_pose = HeadPose()
        if not was_closed:
            with contextlib.suppress(Exception):
                previous.finder.mp_face_mesh.close()

    def close(self) -> None:
        """Release the vision graph; safe to call repeatedly."""
        if self._closed:
            return
        self._closed = True
        self.gestures.finder.mp_face_mesh.close()

    def fit(self, features: Any, labels: Any) -> None:
        """Fit the screen-position model on calibration samples.

        Each axis uses ``GAZE_COLUMNS`` and, when ``head_terms`` allows, its own head term;
        every other coefficient is exactly zero, while the model (and the saved profile) keep
        the full feature layout.
        """
        from sklearn.linear_model import Ridge

        np = self.np
        data = np.array(features, dtype=float)
        targets = np.asarray(labels, dtype=float)
        if data.ndim != 2 or data.shape[1] != FEATURE_COUNT or not np.isfinite(data).all():
            raise ValueError(f'calibration needs rows of {FEATURE_COUNT} finite features')
        if targets.shape != (len(data), 2) or not np.isfinite(targets).all():
            raise ValueError('calibration needs one finite screen point per row')
        mean = data.mean(axis=0)
        scale = data.std(axis=0)
        scale[scale < 1e-9] = 1.0
        for pair in HEAD_PAIRS:
            scale[list(pair)] = HEAD_SCALE
        standard = (data - mean) / scale
        gaze = standard[:, GAZE_COLUMNS]
        coef = np.zeros((2, FEATURE_COUNT))
        intercept = np.zeros(2)
        where = np.column_stack([np.ones(len(targets)), targets])
        for axis, pair in enumerate(HEAD_PAIRS):
            head = standard[:, list(pair)].sum(axis=1)
            ridge = Ridge(alpha=RIDGE_ALPHA)
            explained = where @ np.linalg.lstsq(where, head, rcond=None)[0]
            used = ((head - explained) * HEAD_SCALE).std() >= HEAD_MIN_SPREAD
            if used:
                ridge.fit(np.column_stack([gaze, head]), targets[:, axis])
                gain = float(ridge.coef_[-1]) / HEAD_SCALE
                used = HEAD_GAIN[0] <= gain <= HEAD_GAIN[1]
            if not used:
                ridge.fit(gaze, targets[:, axis])
            coef[axis, GAZE_COLUMNS] = ridge.coef_[: len(GAZE_COLUMNS)]
            if used:
                coef[axis, list(pair)] = ridge.coef_[-1]
            intercept[axis] = ridge.intercept_
        self.model = _NumericModel(mean, scale, coef, intercept)

    def predict(self, features: Any) -> Any:
        """Screen position for a feature vector, or None."""
        if self.model is None or features is None:
            return None
        prediction = self.model.predict(features.reshape(1, -1))[0]
        return prediction if self.np.isfinite(prediction).all() else None

    def validate(self, errors: Any) -> dict[str, Any]:
        """Check held-out errors; raises ValueError (and clears the model) when too large."""
        distances = self.np.linalg.norm(self.np.asarray(errors), axis=1)
        if len(distances) < 80 or not self.np.isfinite(distances).all():
            raise ValueError('Not enough valid validation samples')
        error = float(self.np.percentile(distances, 95))
        if error > REDUCED_LIMIT_PX:
            self.model = None
            raise ValueError(
                f'Calibration was not accurate enough: gaze was off by up to {error:.0f} px '
                f'(Sonar needs {REDUCED_LIMIT_PX:.0f} px or less)'
            )
        self.uncertainty = max(48.0, error)
        return {
            'p95_error_px': error,
            'reduced_accuracy': error > VALIDATION_LIMIT_PX,
            'mean_error_px': float(distances.mean()),
            'validation_samples': len(distances),
        }

    def save(self, path: str | Path, identity: dict[str, Any], quality: dict[str, Any]) -> None:
        """Write the fitted model as a numbers-only profile; raises OSError or ValueError."""
        model = self.model
        if not isinstance(model, _NumericModel):
            raise ValueError('No fitted model to save')
        write_profile(
            path,
            {
                'version': 1,
                'adapter': ADAPTER_ID,
                'identity': identity,
                'created': time.time(),
                'quality': quality,
                'uncertainty': self.uncertainty,
                'mean': model.mean.tolist(),
                'scale': model.scale.tolist(),
                'coef': model.coef.tolist(),
                'intercept': model.intercept.tolist(),
                'head_position': self.gestures.starting_head_position.tolist(),
                'head_size': self.gestures.starting_size.tolist(),
            },
        )

    def load(self, path: str | Path, identity: dict[str, Any], now: float | None = None) -> bool:
        """Adopt a saved profile if it is valid for ``identity``.

        A missing file is normal. Any other unusable profile is set aside so it is not
        retried on every start, and ``profile_problem`` explains why.
        """
        path = Path(path)
        self.model = None
        self.profile_problem = None
        try:
            self._adopt(path, identity, time.time() if now is None else now)
        except FileNotFoundError:
            return False
        except ProfileError as exc:
            self._reject(path, str(exc), exc.expired)
        except (ValueError, KeyError, TypeError, OverflowError, RecursionError):
            self._reject(path, 'could not be understood')
        except OSError:
            self.profile_problem = 'Saved calibration could not be read · calibrate again'
        else:
            return True
        self.model = None
        return False

    def _reject(self, path: Path, reason: str, expired: bool = False) -> None:
        quarantine_profile(path, delete=expired)
        self.profile_problem = (
            'Saved calibration expired · calibrate again'
            if expired
            else f'Saved calibration {reason} and was set aside · calibrate again'
        )

    def _adopt(self, path: Path, identity: dict[str, Any], now: float) -> None:
        info = path.stat()
        if not stat.S_ISREG(info.st_mode) or info.st_size > 1048576:
            raise ProfileError('is not a usable file')
        data = json.loads(path.read_text())
        if data['version'] != 1:
            raise ProfileError('has an unknown version')
        if data['adapter'] != ADAPTER_ID:
            raise ProfileError('was made with a different tracker version')
        if data['identity'] != identity:
            raise ProfileError('belongs to a different camera or display')
        created = data['created']
        if isinstance(created, bool) or not isinstance(created, (int, float)):
            raise ProfileError('has no creation time')
        if not math.isfinite(created) or created - now > CLOCK_SKEW:
            raise ProfileError('has an invalid creation time')
        if now - created > PROFILE_MAX_AGE:
            raise ProfileError('expired', expired=True)
        np = self.np
        mean = np.array(data['mean'], dtype=float)
        scale = np.array(data['scale'], dtype=float)
        coef = np.array(data['coef'], dtype=float)
        intercept = np.array(data['intercept'], dtype=float)
        head = np.array(data['head_position'], dtype=float)
        size = np.array(data['head_size'], dtype=float)
        uncertainty = data['uncertainty']
        if (
            mean.ndim != 1
            or scale.shape != mean.shape
            or coef.shape != (2, len(mean))
            or intercept.shape != (2,)
            or len(mean) != FEATURE_COUNT
            or (scale <= 0).any()
            or not all(np.isfinite(a).all() for a in (mean, scale, coef, intercept))
            or isinstance(uncertainty, bool)
            or not 48 <= uncertainty <= 160
            or head.shape != (1, 2)
            or size.shape != (1, 2)
            or not np.isfinite(head).all()
            or not np.isfinite(size).all()
            or (size <= 0).any()
        ):
            raise ProfileError('has invalid numbers')
        # Every check passed; only now change tracker state.
        self.model = _NumericModel(mean, scale, coef, intercept)
        self.uncertainty = float(uncertainty)
        self.gestures.starting_head_position, self.gestures.starting_size = head, size
