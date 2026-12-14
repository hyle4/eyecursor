# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Text-only camera health; no image leaves the tracking process."""

import time
from typing import Any


def camera_message(brightness: float, face_visible: bool, blink: bool = False) -> str:
    """Human-readable status for one camera observation."""
    if brightness < 24 and not face_visible:
        return 'Camera connected · image too dark for tracking'
    if not face_visible:
        return 'Image received · face not detected yet'
    if blink:
        return 'Face found · blink normally; waiting for open eyes'
    return 'Face found · ready to calibrate'


class CameraHealth:
    """Distinguish a sustained blank feed from startup exposure and missing faces.

    This is an observation of the pixels, not a diagnosis of a shutter, driver,
    sensor, or room lighting. Only aggregate numbers leave this object.
    """

    def __init__(self) -> None:
        self.blank_since: float | None = None

    def reset(self) -> None:
        """Forget any blank-feed streak."""
        self.blank_since = None

    def observe(
        self, frame: Any, features: Any, blink: bool = False, now: float | None = None
    ) -> dict[str, Any]:
        """Summarize one frame as numbers and text only."""
        now = time.monotonic() if now is None else now
        # A small luminance sample avoids processing another HD image just for
        # diagnostics. Channel averaging excludes constant color from detail.
        sample = frame[:: max(1, frame.shape[0] // 90), :: max(1, frame.shape[1] // 160)]
        gray = sample.mean(axis=2) if sample.ndim == 3 else sample
        brightness, contrast = float(gray.mean()), float(gray.std())
        visible = features is not None
        if not visible and brightness < 24 and contrast < 2.5:
            if self.blank_since is None:
                self.blank_since = now
        else:
            self.reset()
        blank_seconds = 0 if self.blank_since is None else max(0, now - self.blank_since)
        if self.blank_since is not None and blank_seconds >= 2:
            state = 'blank'
            message = (
                'Camera connected, but the image stays blank. '
                'Tracking needs a usable image; you can retry the camera check.'
            )
        else:
            state = (
                ('blink' if blink else 'ready')
                if visible
                else ('low_light' if brightness < 24 else 'face_missing')
            )
            message = camera_message(brightness, visible, blink)
        return {
            'message': message,
            'state': state,
            'face_visible': visible,
            'brightness': round(brightness, 1),
            'contrast': round(contrast, 1),
            'blank_seconds': round(blank_seconds, 1),
        }
