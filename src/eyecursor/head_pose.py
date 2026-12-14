# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Head rotation and position from face-mesh landmarks, fitted to the user's own face shape.

The first frames of a session are averaged into a 3D face shape (MediaPipe's per-frame depth
is noisy; its average is not) and turned to face the camera. Every later frame's 2D landmark
positions, which are precise, are fitted to that shape with a perspective solver. Only rigid
interior points are used: the face outline slides around the head as it turns, and lids,
brows and mouth move with expression.
"""

import math
from typing import Any

# Nose, eye corners, cheekbones and inner forehead.
INTERIOR = (
    1, 2, 4, 5, 6, 8, 9, 19, 94, 97, 326, 98, 327, 168, 195, 197, 151, 108, 337, 69, 299,
    33, 263, 133, 362, 116, 345, 117, 346, 118, 347, 119, 348, 100, 329, 101, 330, 50, 280,
    36, 266, 123, 352, 111, 340, 143, 372, 129, 358, 47, 277, 126, 355, 142, 371, 203, 423,
)  # fmt: skip
# Left and right counterparts; their direction is the face's left-right axis.
PAIRS = ((33, 263), (133, 362), (116, 345), (117, 346), (50, 280), (123, 352), (129, 358))
# Points spanning the whole face; the normal of their plane is where the face points.
PLANE_POINTS = (
    10, 151, 9, 8, 168, 6, 197, 195, 5, 4, 1, 234, 454, 93, 323, 127, 356, 132, 361, 172, 397,
    152, 148, 377,
)  # fmt: skip
REFERENCE_FRAMES = 15
# The reference waits for frames in which the face held its direction (about 3 degrees), so a
# head that is still moving at the start does not skew every later angle.
REFERENCE_STEADY = 0.05
LIMIT = math.radians(60)


def focal_length(width: int) -> float:
    """A guessed focal length in pixels (about 53 degrees across); fitted gains absorb errors."""
    return float(width)


def unproject(points: Any, width: int, height: int) -> Any:
    """Face-mesh pixels and relative depth as a 3D shape, undoing the camera's perspective.

    The mesh gives image positions, in which nearer parts (the nose) appear larger, and depth
    in pixels at the face's distance, so ``depth / focal`` is the relative distance of each
    point and the face's own distance cancels out.
    """
    import numpy as np

    focal = focal_length(width)
    nearer = 1 + points[:, 2] / focal
    return np.column_stack(
        [
            (points[:, 0] - width / 2) * nearer,
            (points[:, 1] - height / 2) * nearer,
            points[:, 2],
        ]
    )


def plane_normal(shape: Any) -> Any:
    """Unit normal of the face plane, pointing into the head."""
    import numpy as np

    plane = shape[list(PLANE_POINTS)]
    normal = np.linalg.svd(plane - plane.mean(axis=0), full_matrices=False)[2][-1]
    return -normal if normal[2] < 0 else normal  # MediaPipe depth grows away from the camera


def frontal_shape(mean: Any) -> Any:
    """Interior points of an unprojected face shape, centred and turned to face the camera."""
    import numpy as np

    normal = plane_normal(mean)
    across = np.mean([mean[b] - mean[a] for a, b in PAIRS], axis=0)
    across = across - (across @ normal) * normal
    length = float(np.linalg.norm(across))
    if not math.isfinite(length) or length < 1e-6:
        raise ValueError('degenerate face shape')
    across = across / length
    axes = np.vstack([across, np.cross(normal, across), normal])
    rigid = mean[list(INTERIOR)]
    return np.ascontiguousarray((rigid - rigid.mean(axis=0)) @ axes.T)


class HeadPose:
    """Per-frame head pose relative to the camera, after a short reference phase."""

    def __init__(self) -> None:
        self.reference: Any = None
        self._frames: list[Any] = []
        self._guess: Any = None

    def reset(self) -> None:
        """Forget the face shape; the next frames build a new one."""
        self.reference, self._frames, self._guess = None, [], None

    def update(
        self, points: Any, width: int, height: int
    ) -> tuple[float, float, float, float] | None:
        """``(yaw, pitch, across, down)`` in radians, or None.

        ``points`` are face-mesh landmarks ``(x, y, depth)`` in pixels of the mirrored image.
        Yaw and pitch are where the face points: positive toward image right (the user's
        right) and down. ``across`` and ``down`` are the direction from the camera to the
        face. None while the reference shape is being built or when a frame cannot be fitted.
        """
        import numpy as np

        data = np.asarray(points, dtype=float)
        if data.ndim != 2 or data.shape[0] < 478 or data.shape[1] < 3:
            return None
        if not np.isfinite(data[:, :3]).all() or width <= 0 or height <= 0:
            return None
        if self.reference is None:
            self._build(unproject(data[:, :3], width, height))
            return None
        return self._solve(data, width, height)

    def _build(self, shape: Any) -> None:
        import numpy as np

        try:
            normal = plane_normal(shape)
        except np.linalg.LinAlgError:
            return
        if not np.isfinite(normal).all():
            return
        self._frames = [*self._frames[-(REFERENCE_FRAMES - 1) :], (shape, normal)]
        if len(self._frames) < REFERENCE_FRAMES:
            return
        normals = np.asarray([n for _, n in self._frames])
        spread = float(np.linalg.norm(normals - normals.mean(axis=0), axis=1).max())
        if spread > REFERENCE_STEADY:
            return  # still moving: slide the window and wait
        try:
            self.reference = frontal_shape(np.mean([s for s, _ in self._frames], axis=0))
        except (ValueError, np.linalg.LinAlgError):
            self.reference = None
        self._frames = []

    def _solve(
        self, data: Any, width: int, height: int
    ) -> tuple[float, float, float, float] | None:
        import cv2
        import numpy as np

        focal = focal_length(width)
        camera = np.array([[focal, 0, width / 2], [0, focal, height / 2], [0, 0, 1]], dtype=float)
        image = np.ascontiguousarray(data[list(INTERIOR), :2])
        distortion = np.zeros((4, 1))
        try:
            if self._guess is None:
                ok, rvec, tvec = cv2.solvePnP(
                    self.reference, image, camera, distortion, flags=cv2.SOLVEPNP_SQPNP
                )
            else:
                ok, rvec, tvec = cv2.solvePnP(
                    self.reference,
                    image,
                    camera,
                    distortion,
                    self._guess[0].copy(),
                    self._guess[1].copy(),
                    True,
                    cv2.SOLVEPNP_ITERATIVE,
                )
        except cv2.error:
            ok = False
        if not ok:
            self._guess = None
            return None
        forward = -cv2.Rodrigues(rvec)[0][:, 2]
        depth = float(tvec[2][0])
        if forward[2] >= 0 or depth <= 0:
            self._guess = None
            return None
        pose = (
            math.atan2(float(forward[0]), float(-forward[2])),
            math.atan2(float(forward[1]), float(-forward[2])),
            math.atan(float(tvec[0][0]) / depth),
            math.atan(float(tvec[1][0]) / depth),
        )
        if not all(math.isfinite(v) and abs(v) <= LIMIT for v in pose):
            self._guess = None
            return None
        self._guess = (rvec, tvec)
        return pose
