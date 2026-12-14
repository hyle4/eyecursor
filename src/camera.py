"""Capture continuously, retain one fresh frame, and release in the capture owner."""
import threading
import time


class Camera:
    def __init__(self, camera_index=0):
        self.camera_index = camera_index
        self.latest = None
        self.sequence = 0
        self.error = ''
        self.fps = 0
        self.lock = threading.Lock()
        self.ready = threading.Event()
        self.stop_event = threading.Event()
        self.thread = None

    def start(self):
        self.thread = threading.Thread(target=self._capture, name='eyecursor-camera', daemon=True)
        self.thread.start()
        if not self.ready.wait(5) or self.error:
            raise RuntimeError(self.error or 'Camera did not respond')

    def _capture(self):
        import cv2
        capture = (cv2.VideoCapture(self.camera_index, cv2.CAP_V4L2)
                   if hasattr(cv2, 'CAP_V4L2') else cv2.VideoCapture(self.camera_index))
        try:
            if not capture.isOpened():
                self.error = f'Camera {self.camera_index} unavailable'
                self.ready.set()
                return
            # Request the camera's compressed HD mode before dimensions; uncompressed
            # 720p on this UVC device is limited to 10 fps. Unsupported setters safely
            # retain the driver's supported format, which profiles identify explicitly.
            if hasattr(cv2, 'VideoWriter_fourcc'):
                for prop, value in ((cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'MJPG')),
                                    (cv2.CAP_PROP_FRAME_WIDTH, 1280),
                                    (cv2.CAP_PROP_FRAME_HEIGHT, 720),
                                    (cv2.CAP_PROP_FPS, 30)):
                    capture.set(prop, value)
            capture.set(cv2.CAP_PROP_BUFFERSIZE, 1)
            last = time.monotonic()
            failures = 0
            while not self.stop_event.is_set():
                ok, frame = capture.read()
                now = time.monotonic()
                if not ok:
                    with self.lock:
                        self.latest = None
                        self.fps = 0
                    failures += 1
                    if failures >= 20:
                        self.error = 'Camera opened but stopped delivering frames. Retry the camera check.'
                        break
                    self.stop_event.wait(.05)
                    continue
                failures = 0
                with self.lock:
                    self.sequence += 1
                    self.latest = (frame, now, self.sequence)
                    self.fps = 1 / max(now-last, .001)
                last = now
                self.ready.set()
        except Exception as exc:
            self.error = f'Camera feed stopped: {type(exc).__name__}'
            with self.lock:
                self.latest = None
        finally:
            capture.release()
            with self.lock:
                self.latest = None
                self.fps = 0
            self.ready.set()

    def snapshot(self):
        with self.lock:
            return self.latest

    def read_frame(self):
        sample = self.snapshot()
        return (True, sample[0]) if sample else (False, None)

    def stop(self):
        self.stop_event.set()
        if self.thread:
            self.thread.join(timeout=2)
