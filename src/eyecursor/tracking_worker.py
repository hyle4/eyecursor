#!/usr/bin/env python3
"""Camera/estimation process. Its stdout is a bounded JSON event stream."""

import argparse
import json
import queue
import signal
import sys
import threading
import time
from dataclasses import asdict

from eyecursor.calibration import CalibrationSession, profile_path
from eyecursor.camera import Camera
from eyecursor.camera_check import CameraHealth
from eyecursor.filters import PointSmoother
from eyecursor.sonar import GazeSample


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--camera', type=int, default=0)
    parser.add_argument('--geometry', required=True)
    parser.add_argument('--cutoff', type=float, default=4)
    parser.add_argument('--beta', type=float, default=0.5)
    parser.add_argument('--check-only', action='store_true')
    args = parser.parse_args()
    geometry = json.loads(args.geometry)
    width, height = geometry['width'], geometry['height']
    stopping = threading.Event()
    commands = queue.Queue(maxsize=16)
    signal.signal(signal.SIGTERM, lambda *_: stopping.set())
    signal.signal(signal.SIGINT, lambda *_: stopping.set())

    def emit(kind, **data):
        print(json.dumps({'kind': kind, **data}, allow_nan=False), flush=True)

    def inputs():
        for line in sys.stdin:
            try:
                if len(line) > 8192:
                    raise ValueError('Command too long')
                data = json.loads(line)
                if data.get('name') == 'stop':
                    stopping.set()
                    return
                commands.put_nowait(data)
            except (ValueError, queue.Full):
                stopping.set()
                return
        stopping.set()

    threading.Thread(target=inputs, name='eyecursor-tracker-control', daemon=True).start()
    camera = Camera(args.camera)
    tracker = None
    try:
        camera.start()
        if stopping.is_set():
            return 0
        emit('status', message='Loading eye tracker')
        from eyecursor.tracker import FaceTracker

        tracker = FaceTracker()
        first = camera.snapshot()
        if first is None:
            raise RuntimeError('No camera frame')
        frame = first[0]
        identity = {
            'camera': args.camera,
            'capture': list(frame.shape[:2]),
            'display': {k: geometry[k] for k in ('name', 'width', 'height', 'scale', 'transform')},
        }
        profile = profile_path(identity)
        reused = tracker.load(profile, identity)
        calibration = None
        calibration_requested = not args.check_only
        camera_status_enabled = True
        face_ready_since = None
        camera_health = CameraHealth()
        smoother = PointSmoother(args.cutoff, args.beta, width, height, asymmetric=False)
        last_sequence, last_status, last_camera_status = 0, 0, 0
        last_camera_state = ''
        while not stopping.is_set():
            now = time.monotonic()
            while not commands.empty():
                message = commands.get_nowait()
                if message['name'] == 'calibrate':
                    tracker.reset()
                    calibration = None
                    calibration_requested = True
                    camera_status_enabled = True
                    face_ready_since = None
                    reused = False
                    smoother.reset()
                elif message['name'] == 'camera_status':
                    camera_status_enabled = bool(message['value'])
                elif message['name'] == 'pause_calibration' and calibration:
                    calibration.set_paused(bool(message['value']), now)
                    emit('calibration', progress=asdict(calibration.progress()))
                elif message['name'] == 'configure':
                    smoother.configure(message.get('cutoff'), message.get('beta'))
            if camera.error:
                raise RuntimeError(camera.error)
            snapshot = camera.snapshot()
            if snapshot is None or now - snapshot[1] > 1:
                camera_health.reset()
                face_ready_since = None
                if now - last_status >= 0.1:
                    emit('sample', sample=asdict(GazeSample(now)))
                    emit(
                        'camera_status',
                        state='unavailable',
                        face_visible=False,
                        message='Camera stopped sending images · retry the camera check',
                    )
                    last_camera_state = 'unavailable'
                    emit(
                        'metrics', fps=0, frame_age_ms=(now - snapshot[1]) * 1000 if snapshot else 0
                    )
                    last_status = now
                stopping.wait(0.01)
                continue
            if snapshot[2] == last_sequence:
                stopping.wait(0.005)
                continue
            frame, captured, last_sequence = snapshot
            if list(frame.shape[:2]) != identity['capture']:
                raise RuntimeError('Camera resolution changed; restart calibration')
            features, blink = tracker.features(frame)
            health = camera_health.observe(frame, features, blink, captured)
            report_health = (
                camera_status_enabled
                or health['state'] == 'blank'
                or last_camera_state in ('blank', 'unavailable')
            )
            if report_health and now - last_camera_status >= 0.25:
                emit('camera_status', **health)
                emit('metrics', fps=camera.fps, frame_age_ms=(time.monotonic() - captured) * 1000)
                last_camera_status = now
                last_camera_state = health['state']
            if calibration_requested:
                emit('sample', sample=asdict(GazeSample(captured, blink=blink)))
                if features is None or blink:
                    face_ready_since = None
                elif face_ready_since is None:
                    face_ready_since = now
                elif now - face_ready_since >= 0.4:
                    calibration_requested = False
                    camera_status_enabled = False
                    calibration = CalibrationSession(width, height)
                    if reused:
                        calibration.index = 5
                    emit('calibration', progress=asdict(calibration.progress()))
                continue
            prediction = tracker.predict(features) if features is not None and not blink else None
            if calibration is not None:
                event = calibration.collect(features, prediction, now, blink)
                emit('sample', sample=asdict(GazeSample(captured, blink=blink)))
                if event == 'fit':
                    tracker.fit(calibration.features, calibration.labels)
                elif event == 'timeout':
                    tracker.model = None
                    emit(
                        'error',
                        message='Calibration paused: marker timed out. Retry when comfortable.',
                    )
                elif event == 'validate':
                    try:
                        quality = tracker.validate(calibration.errors)
                        if not reused:
                            tracker.save(profile, identity, quality)
                        calibration = None
                        emit('calibrated', quality=quality, uncertainty=tracker.uncertainty)
                    except ValueError as exc:
                        calibration.failed = True
                        emit('error', message=str(exc))
                if calibration and (event or now - last_status >= 0.2):
                    hint = health['message'] if features is None else None
                    emit('calibration', progress=asdict(calibration.progress(hint)))
                    last_status = now
                continue
            valid = prediction is not None and not blink
            if valid:
                x, y = float(prediction[0]), float(prediction[1])
                valid = -0.2 * width <= x <= 1.2 * width and -0.2 * height <= y <= 1.2 * height
                if valid:
                    x, y = smoother.update(captured, (x, y))
            else:
                x = y = 0
                smoother.reset()
            emit(
                'sample',
                sample=asdict(
                    GazeSample(
                        captured,
                        x + geometry['x'],
                        y + geometry['y'],
                        valid,
                        blink,
                        tracker.uncertainty,
                    )
                ),
            )
            if now - last_status >= 1:
                emit('metrics', fps=camera.fps, frame_age_ms=(time.monotonic() - captured) * 1000)
                last_status = now
    except Exception as exc:
        emit('error', message=f'Tracking unavailable: {type(exc).__name__}: {exc}')
        return 1
    finally:
        camera.stop()
        if tracker is not None:
            tracker.close()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
