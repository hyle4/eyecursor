# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Capture continuously, retain one fresh frame, and release in the capture owner."""

import os
import struct
import threading
import time
from pathlib import Path
from typing import Any

Snapshot = tuple[Any, float, int]

# V4L2 "exposure, dynamic framerate" (V4L2_CID_EXPOSURE_AUTO_PRIORITY). When it is on, UVC
# cameras lengthen exposure indoors by dropping to 15 or 10 fps, which starves gaze tracking.
EXPOSURE_AUTO_PRIORITY = 0x009A0903
VIDIOC_G_CTRL = 0xC008561B
VIDIOC_S_CTRL = 0xC008561C


def set_control(device: str, control: int, value: int) -> int | None:
    """Set a V4L2 control on ``device``; return its previous value, or None if unsupported."""
    try:
        import fcntl

        descriptor = os.open(device, os.O_RDWR | os.O_NONBLOCK)
    except (ImportError, OSError):
        return None
    try:
        buffer = bytearray(struct.pack('Ii', control, 0))
        fcntl.ioctl(descriptor, VIDIOC_G_CTRL, buffer)
        previous = int(struct.unpack('Ii', buffer)[1])
        if previous != value:
            fcntl.ioctl(descriptor, VIDIOC_S_CTRL, bytearray(struct.pack('Ii', control, value)))
        return previous
    except OSError:
        return None
    finally:
        os.close(descriptor)


def stable_device_id(
    index: int, dev_root: str | Path = '/dev', v4l_root: str | Path = '/dev/v4l'
) -> str:
    """Name a camera by hardware: its by-id entry, else by-path, else its index.

    OpenCV addresses devices as ``/dev/video<index>``, and that number changes with
    plug order. The ``/dev/v4l`` symlinks follow the device instead.
    """
    try:
        node = (Path(dev_root) / f'video{index}').resolve(strict=True)
    except OSError:
        return f'index:{index}'
    for kind in ('by-id', 'by-path'):
        try:
            entries = sorted((Path(v4l_root) / kind).iterdir())
        except OSError:
            continue
        for entry in entries:
            try:
                if entry.resolve(strict=True) == node:
                    return f'{kind}:{entry.name}'
            except OSError:
                continue
    return f'index:{index}'


class Camera:
    """Latest-frame camera reader running in its own thread."""

    def __init__(
        self, camera_index: int = 0, start_timeout: float = 10.0, stop_timeout: float = 3.0
    ) -> None:
        self.camera_index = camera_index
        self.start_timeout = start_timeout
        self.stop_timeout = stop_timeout
        self.latest: Snapshot | None = None
        self.sequence = 0
        self.error = ''
        self.fps = 0.0
        self.lock = threading.Lock()
        self.ready = threading.Event()
        self.stop_event = threading.Event()
        self.thread: threading.Thread | None = None
        self._release_lock = threading.Lock()
        self._released = False
        self._exposure_priority: int | None = None

    @property
    def device(self) -> str:
        return f'/dev/video{self.camera_index}'

    def start(self) -> None:
        """Open the device and wait for the first frame; raises RuntimeError on failure."""
        self.thread = threading.Thread(target=self._capture, name='eyecursor-camera', daemon=True)
        self.thread.start()
        if not self.ready.wait(self.start_timeout) or self.error:
            raise RuntimeError(self.error or 'Camera did not respond')

    def _release(self, capture: Any) -> None:
        """Release the device once, however many exit paths reach here."""
        with self._release_lock:
            if self._released:
                return
            self._released = True
        capture.release()
        if self._exposure_priority:
            set_control(self.device, EXPOSURE_AUTO_PRIORITY, self._exposure_priority)

    def _capture(self) -> None:
        capture: Any = None
        try:
            import cv2

            capture = (
                cv2.VideoCapture(self.camera_index, cv2.CAP_V4L2)
                if hasattr(cv2, 'CAP_V4L2')
                else cv2.VideoCapture(self.camera_index)
            )
            if not capture.isOpened():
                self.error = f'Camera {self.camera_index} unavailable'
                return
            # Request the camera's compressed HD mode before dimensions; uncompressed
            # 720p on this UVC device is limited to 10 fps. Unsupported setters safely
            # retain the driver's supported format, which profiles identify explicitly.
            if hasattr(cv2, 'VideoWriter_fourcc'):
                for prop, value in (
                    (cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG')),
                    (cv2.CAP_PROP_FRAME_WIDTH, 1280),
                    (cv2.CAP_PROP_FRAME_HEIGHT, 720),
                    (cv2.CAP_PROP_FPS, 30),
                ):
                    capture.set(prop, value)
            capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            # Keep the requested frame rate; the previous setting is restored on release.
            self._exposure_priority = set_control(self.device, EXPOSURE_AUTO_PRIORITY, 0)
            last = time.monotonic()
            failures = 0
            while not self.stop_event.is_set():
                ok, frame = capture.read()
                now = time.monotonic()
                if not ok:
                    with self.lock:
                        self.latest = None
                        self.fps = 0.0
                    failures += 1
                    if failures >= 20:
                        self.error = (
                            'Camera opened but stopped delivering frames. Retry the camera check.'
                        )
                        break
                    self.stop_event.wait(0.05)
                    continue
                failures = 0
                with self.lock:
                    self.sequence += 1
                    self.latest = (frame, now, self.sequence)
                    self.fps = 1 / max(now - last, 0.001)
                last = now
                self.ready.set()
        except Exception as exc:
            self.error = f'Camera feed stopped: {type(exc).__name__}'
        finally:
            try:
                if capture is not None:
                    self._release(capture)
            finally:
                with self.lock:
                    self.latest = None
                    self.fps = 0.0
                self.ready.set()

    def snapshot(self) -> Snapshot | None:
        """The newest frame as ``(frame, monotonic_time, sequence)``, or None."""
        with self.lock:
            return self.latest

    def stop(self) -> bool:
        """Ask the capture thread to finish; True when it ended (and released) in time."""
        self.stop_event.set()
        thread = self.thread
        if thread is None or thread is threading.current_thread():
            return True
        thread.join(timeout=self.stop_timeout)
        return not thread.is_alive()
