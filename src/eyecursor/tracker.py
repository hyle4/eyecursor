"""Version-pinned EyeGestures feature adapter with one calibrated prediction per frame.

Avoids the upstream 20-frame moving average and per-frame model-fitting threads.
Calibration fits once, then evaluates on four held-out locations.
"""

import json
import math
import sys
import time
from importlib.metadata import version

from eyecursor.calibration import write_profile


def iris_features(landmarks):
    """Eye-relative iris coordinates, invariant to translation, scale, and roll."""
    if len(landmarks) < 478:
        return None
    values = []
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


def eye_openness(landmarks):
    """Dimensionless lid opening; remains valid when the head rolls."""
    if len(landmarks) < 478:
        return None
    result = []
    for first, second, upper, lower in ((33, 133, 159, 145), (263, 362, 386, 374)):
        a, b, u, low = (landmarks[index] for index in (first, second, upper, lower))
        width = math.hypot(float(b[0] - a[0]), float(b[1] - a[1]))
        if width < 2:
            return None
        result.append(math.hypot(float(u[0] - low[0]), float(u[1] - low[1])) / width)
    return result if all(math.isfinite(v) for v in result) else None


def vision_library():
    if version('eyeGestures') != '3.2.4' or version('mediapipe') != '0.10.21':
        raise RuntimeError(
            'Tracker SDK version differs from the tested adapter; reinstall project dependencies'
        )
    # MediaPipe 0.10.x imports its optional audio recorder eagerly. PortAudio
    # device enumeration can hang before any vision model is constructed.
    # The dedicated vision worker never uses audio; trigger the SDK's optional
    # ImportError fallback during this import and restore the module table afterwards.
    missing = object()
    previous = sys.modules.get('sounddevice', missing)
    sys.modules['sounddevice'] = None
    try:
        from eyeGestures import EyeGestures_v3

        return EyeGestures_v3
    finally:
        if previous is missing:
            sys.modules.pop('sounddevice', None)
        else:
            sys.modules['sounddevice'] = previous


class FaceTracker:
    def __init__(self):
        import numpy as np

        EyeGestures_v3 = vision_library()
        self.np = np
        self.gestures = EyeGestures_v3(calibration_radius=1000)
        self.model = None
        self.uncertainty = 80.0
        self._video_tracking()

    def _video_tracking(self):
        from eyeGestures.face import FaceFinder

        class RGBFaceFinder(FaceFinder):
            def find(self, image):
                # This adapter converts once; feed the graph the supplied RGB image.
                return self.mp_face_mesh.process(image)

        self.gestures.finder.mp_face_mesh.close()
        self.gestures.finder = RGBFaceFinder(static_image_mode=False)

    def features(self, frame):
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

    def reset(self):
        self.close()
        EyeGestures_v3 = vision_library()
        self.gestures = EyeGestures_v3(calibration_radius=1000)
        self._video_tracking()
        self.model = None

    def close(self):
        self.gestures.finder.mp_face_mesh.close()

    def fit(self, features, labels):
        from sklearn.linear_model import Ridge
        from sklearn.pipeline import make_pipeline
        from sklearn.preprocessing import StandardScaler

        self.model = make_pipeline(StandardScaler(), Ridge(alpha=10.0))
        self.model.fit(self.np.asarray(features), self.np.asarray(labels))

    def predict(self, features):
        if self.model is None or features is None:
            return None
        prediction = self.model.predict(features.reshape(1, -1))[0]
        return prediction if self.np.isfinite(prediction).all() else None

    def validate(self, errors):
        distances = self.np.linalg.norm(self.np.asarray(errors), axis=1)
        if len(distances) < 80 or not self.np.isfinite(distances).all():
            raise ValueError('Not enough valid validation samples')
        error = float(self.np.percentile(distances, 95))
        if error > 160:
            self.model = None
            raise ValueError(
                f'Tracking error is {error:.0f} px; adjust camera or lighting and retry'
            )
        self.uncertainty = max(48.0, error)
        return {
            'p95_error_px': error,
            'mean_error_px': float(distances.mean()),
            'validation_samples': len(distances),
        }

    def save(self, path, identity, quality):
        scaler, ridge = self.model.steps[0][1], self.model.steps[1][1]
        write_profile(
            path,
            {
                'version': 1,
                'adapter': 'eyegestures-3.2.4-iris-v3',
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

    def load(self, path, identity):
        self.model = None
        try:
            if path.stat().st_size > 1048576:
                return False
            data = json.loads(path.read_text())
            if (
                data['version'] != 1
                or data['adapter'] != 'eyegestures-3.2.4-iris-v3'
                or data['identity'] != identity
            ):
                return False
            if time.time() - data['created'] > 7 * 86400:
                return False
            np = self.np
            mean, scale = np.array(data['mean']), np.array(data['scale'])
            coef, intercept = np.array(data['coef']), np.array(data['intercept'])
            if (
                mean.ndim != 1
                or scale.shape != mean.shape
                or coef.shape != (2, len(mean))
                or intercept.shape != (2,)
                or len(mean) != 10
                or (scale <= 0).any()
                or not all(np.isfinite(a).all() for a in (mean, scale, coef, intercept))
                or not 48 <= data['uncertainty'] <= 160
            ):
                return False

            class NumericModel:
                def predict(self, values):
                    return ((values - mean) / scale) @ coef.T + intercept

            self.model = NumericModel()
            self.uncertainty = float(data['uncertainty'])
            head, size = np.array(data['head_position']), np.array(data['head_size'])
            if (
                head.shape != (1, 2)
                or size.shape != (1, 2)
                or not np.isfinite(head).all()
                or not np.isfinite(size).all()
                or (size <= 0).any()
            ):
                self.model = None
                return False
            self.gestures.starting_head_position, self.gestures.starting_size = head, size
            return True
        except (OSError, ValueError, KeyError, TypeError):
            self.model = None
            return False
