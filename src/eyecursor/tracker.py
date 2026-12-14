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

EYEGESTURES_VERSION = '3.2.4'
MEDIAPIPE_VERSION = '0.10.21'
# Profiles are bound to the exact vision stack: a MediaPipe change moves landmarks.
# v4: the gaze model uses only iris and lid features (earlier profiles were biased).
ADAPTER_ID = f'eyegestures-{EYEGESTURES_VERSION}-mediapipe-{MEDIAPIPE_VERSION}-iris-v4'
# Feature layout: iris (4), head offset (2), head scale (2), lid openness (2). A five-point
# calibration with a still head cannot identify head-pose terms, and fitting them anyway
# biased every prediction toward the screen centre, so only these columns are used.
GAZE_COLUMNS = (0, 1, 2, 3, 8, 9)
RIDGE_ALPHA = 0.1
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
            landmarks = self.np.asarray(
                [
                    (p.x * frame.shape[1], p.y * frame.shape[0])
                    for p in result.multi_face_landmarks[0].landmark
                ]
            )
            self.gestures.face.landmarks = landmarks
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
            features = self.np.asarray(iris + list(head) + list(scale) + openness)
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

        Columns outside ``GAZE_COLUMNS`` are zeroed before fitting, so their coefficients are
        exactly zero while the model (and the saved profile) keep the full feature layout.
        """
        from sklearn.linear_model import Ridge
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler

        data = self.np.array(features, dtype=float)
        if data.ndim == 2 and data.shape[1] > max(GAZE_COLUMNS):
            nuisance = [i for i in range(data.shape[1]) if i not in GAZE_COLUMNS]
            data[:, nuisance] = 0.0
        self.model = make_pipeline(StandardScaler(), Ridge(alpha=RIDGE_ALPHA))
        self.model.fit(data, self.np.asarray(labels))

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
        steps = getattr(self.model, 'steps', None)
        if steps is None:
            raise ValueError('No fitted model to save')
        scaler, ridge = steps[0][1], steps[1][1]
        write_profile(
            path,
            {
                'version': 1,
                'adapter': ADAPTER_ID,
                'identity': identity,
                'created': time.time(),
                'quality': quality,
                'uncertainty': self.uncertainty,
                'mean': scaler.mean_.tolist(),
                'scale': scaler.scale_.tolist(),
                'coef': ridge.coef_.tolist(),
                'intercept': ridge.intercept_.tolist(),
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
            or len(mean) != 10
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
