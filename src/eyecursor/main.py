#!/usr/bin/env python3
"""Eyecursor Sonar: quiet reading, held preview, one deliberate activation."""

import argparse
import json
import os
import signal
import sys
import time
from dataclasses import asdict
from pathlib import Path

from PySide6.QtCore import QEvent, QObject, QPoint, QProcess, QProcessEnvironment, Qt, QTimer
from PySide6.QtGui import QColor, QCursor, QIcon, QPainter, QPixmap
from PySide6.QtWidgets import QApplication, QMenu, QSystemTrayIcon

from eyecursor import paths
from eyecursor.bridge import DEFAULT_SOCKET, Bridge, MemoryBridge
from eyecursor.config import DEFAULT_CONFIG_PATH, ConfigManager
from eyecursor.metrics import Metrics
from eyecursor.sonar import ActionDispatcher, GazeSample, SonarEngine, TargetCandidate
from eyecursor.ui_calibration import CalibrationUI
from eyecursor.ui_overlay import SettingsOverlay


class Controller(QObject):
    def __init__(self, app, args):
        super().__init__()
        self.app, self.args = app, args
        self.config = ConfigManager(args.config)
        self.engine = SonarEngine(
            self.config.get('acquisition_ms'),
            self.config.get('hysteresis_ms'),
            self.config.get('sample_age_ms'),
            self.config.get('acquisition_radius'),
        )
        self.engine.trigger_label = self.config.get('trigger_key')
        self.metrics = Metrics('baseline' if args.baseline else 'sonar')
        self.settings = SettingsOverlay(self.config)
        self.started = False
        self.checking_camera = False
        self.camera_problem = False
        self.tracking_failure = ''
        self.settings.start_requested.connect(self.start_sonar)
        self.settings.camera_check_requested.connect(self.check_camera)
        self.calibration = CalibrationUI()
        self.settings.setting_changed.connect(self.configure)
        self.settings.pause_requested.connect(self.toggle_pause)
        self.settings.recalibrate_requested.connect(self.recalibrate)
        self.settings.close_requested.connect(self.shutdown)
        self.calibration.pause_requested.connect(
            lambda value: self.worker_command('pause_calibration', value=value)
        )
        self.calibration.retry_requested.connect(self.recalibrate)
        self.calibration.cancel_requested.connect(self.cancel_calibration)
        self.bridge_error = ''
        self.bridge = MemoryBridge() if args.demo or args.headless else Bridge(args.socket)
        if not args.demo and not args.headless:
            try:
                self.bridge.start()
            except (OSError, ValueError, RuntimeError) as exc:
                self.bridge_error = f'Local desktop connection unavailable: {exc}'
                self.bridge = MemoryBridge()
        self.helper, self.worker = QProcess(self), QProcess(self)
        self.helper.finished.connect(self.helper_finished)
        self.helper.errorOccurred.connect(
            lambda _: self.desktop_error('Native helper could not start')
        )
        self.helper.readyReadStandardError.connect(self.helper_error)
        self.worker.readyReadStandardOutput.connect(self.read_worker)
        self.worker.readyReadStandardError.connect(self.worker_error)
        self.worker.finished.connect(self.worker_finished)
        self.worker.errorOccurred.connect(
            lambda _: self.tracking_error('Tracking process could not start')
        )
        self.worker_buffer = bytearray()
        self.geometry = None
        self.screen = app.primaryScreen()
        self.calibrated = args.demo
        self.browser_verified = args.demo
        self.stopping = False
        self.stopping_worker = False
        self.worker_generation = 0
        self.pending_restart = False
        self.last_view = None
        self.last_send = 0
        self.fps = 0
        self.frame_age = 0
        self.press_time = None
        self.was_ready = False
        self.last_selected = None
        self.quality = {}
        self.last_scroll = 0
        self.status_notice = ('', 0)
        self.demo = self.preview = None
        self.demo_point = None
        self.dispatcher = ActionDispatcher(self.execute, enabled=args.demo)
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.timeout.connect(self.save_settings)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(25)
        app.installEventFilter(self)
        self.tray = self.create_tray()
        if args.demo:
            from eyecursor.demo_ui import DemoPreview, DemoWindow

            self.demo = DemoWindow()
            self.engine.trigger_label = 'Space'
            self.demo.on_close = self.shutdown
            self.preview = DemoPreview(self.demo)
            self.demo.show()
            if args.smoke:
                QTimer.singleShot(80, self.smoke_begin)
        elif not args.headless:
            self.settings.show()
            self.settings.status.setText(
                'Ready · press Start Sonar to check your camera and calibrate'
            )
            if self.bridge_error:
                self.settings.status.setText(self.bridge_error)
            else:
                environment = QProcessEnvironment.systemEnvironment()
                environment.insert('PYTHONPATH', str(paths.package_parent()))
                self.helper.setProcessEnvironment(environment)
                self.helper.start(
                    paths.system_python(),
                    [
                        '-m',
                        'eyecursor.desktop_helper',
                        '--socket',
                        str(args.socket),
                        '--owner-pid',
                        str(os.getpid()),
                    ],
                )
        if args.enable_actions:
            self.config.set('actuation_enabled', True)
            self.settings.enable_actions.setChecked(True)

    def create_tray(self):
        tray = QSystemTrayIcon(self)
        pixmap = QPixmap(32, 32)
        pixmap.fill(Qt.transparent)
        painter = QPainter(pixmap)
        painter.setRenderHint(QPainter.Antialiasing)
        painter.setPen(QColor('#88bedf'))
        painter.drawEllipse(4, 4, 24, 24)
        painter.drawEllipse(11, 11, 10, 10)
        painter.end()
        tray.setIcon(QIcon(pixmap))
        tray.setToolTip('Eyecursor Sonar · hold F8 to select')
        menu = QMenu()
        menu.addAction('Comfort and controls', self.settings.show)
        menu.addAction('Pause / resume', self.toggle_pause)
        menu.addAction('Calibrate', self.recalibrate)
        menu.addAction('Quit', self.shutdown)
        tray.setContextMenu(menu)
        tray.activated.connect(lambda _: self.settings.show())
        if QSystemTrayIcon.isSystemTrayAvailable():
            tray.show()
        return tray

    def eventFilter(self, watched, event):
        # Real global input uses compositor bindings. The playground and settings
        # also support local keyboard events without grabbing another app's focus.
        if (
            self.stopping
            or event.type() not in (QEvent.KeyPress, QEvent.KeyRelease)
            or event.isAutoRepeat()
        ):
            return False
        if event.key() == Qt.Key_F8 or (
            self.demo and event.key() == Qt.Key_Space and not self.calibration.is_active
        ):
            self.handle_command('begin' if event.type() == QEvent.KeyPress else 'end')
            return True
        session = self.engine.session
        if event.type() == QEvent.KeyPress and session and session.held:
            names = {
                Qt.Key_Escape: 'cancel',
                Qt.Key_Tab: 'next',
                Qt.Key_Backtab: 'previous',
                Qt.Key_Up: 'up',
                Qt.Key_Down: 'down',
            }
            if event.key() in names:
                self.handle_command(names[event.key()])
                return True
        return False

    def configure(self, key, value):
        try:
            self.config.set(key, value)
        except ValueError as exc:
            self.settings.status.setText(str(exc))
            return
        self.save_timer.start(250)
        self.cancel('Comfort settings changed')
        self.engine.configure(
            self.config.get('acquisition_ms'),
            self.config.get('hysteresis_ms'),
            self.config.get('sample_age_ms'),
            self.config.get('acquisition_radius'),
        )
        if key in ('smoothing_min_cutoff', 'smoothing_beta'):
            self.worker_command(
                'configure',
                cutoff=self.config.get('smoothing_min_cutoff'),
                beta=self.config.get('smoothing_beta'),
            )
        if key == 'theme':
            self.settings.apply_theme()
        if key == 'camera_index' and self.geometry and (self.started or self.checking_camera):
            self.start_tracker()

    def save_settings(self):
        try:
            self.config.save()
        except OSError as exc:
            self.settings.status.setText(f'Settings could not be saved: {exc}')

    def cancel(self, reason='Cancelled'):
        if self.engine.session and self.engine.session.held and not self.engine.session.cancelled:
            self.metrics.counts['cancellations'] += 1
        self.engine.cancel(reason)
        self.bridge.send({'kind': 'reset', 'cancel': True})

    def toggle_pause(self):
        self.cancel('Paused')
        self.engine.pause(not self.engine.paused)
        self.settings.pause_button.setText('Resume' if self.engine.paused else 'Pause')

    def handle_command(self, name, reason='Cancelled'):
        now = time.monotonic()
        if name == 'begin':
            if not self.calibrated or self.engine.paused:
                self.settings.status.setText(
                    'Paused' if self.engine.paused else 'Calibrate before selecting'
                )
                self.bridge.send({'kind': 'reset', 'cancel': True})
                return
            was_held = bool(self.engine.session and self.engine.session.held)
            self.engine.press(now)
            if not was_held and self.engine.session and self.engine.session.held:
                self.metrics.counts['attempts'] += 1
                self.press_time, self.was_ready = now, False
                self.last_scroll = 0
        elif name == 'end':
            intent = self.engine.release(now)
            if intent:
                self.dispatcher.enabled = self.actions_ready()
                self.metrics.counts['confirmed_intentions'] += 1
                if not self.dispatcher.dispatch(intent):
                    self.metrics.counts['preview_only_releases'] += 1
            self.bridge.send({'kind': 'reset', 'cancel': False})
        elif name == 'cancel':
            self.cancel(reason)
        elif name in ('next', 'previous'):
            self.engine.cycle(1 if name == 'next' else -1, now)
            self.metrics.counts['candidate_cycles'] += 1
        elif name in ('up', 'down'):
            direction = 1 if name == 'down' else -1
            if (
                self.engine.scroll(direction, now)
                and self.actions_ready()
                and now - self.last_scroll >= self.config.get('scroll_interval_ms') / 1000
            ):
                self.last_scroll = now
                self.bridge.send(
                    {
                        'kind': 'scroll',
                        'direction': direction,
                        'timestamp': now,
                        'window': self.engine.window,
                    }
                )
        elif name == 'pause':
            self.toggle_pause()
        elif name == 'start':
            self.start_sonar()
        elif name == 'camera':
            self.check_camera()
        elif name == 'settings':
            self.settings.show()
        elif name == 'calibrate':
            self.recalibrate()
        elif name == 'quit':
            self.shutdown()
        self.update_view(now)

    def execute(self, intent):
        if self.demo:
            self.demo.buttons[int(intent.target.identity)].click()
            self.metrics.counts['successful_actions'] += 1
        else:
            if not self.bridge.send({'kind': 'execute', **asdict(intent)}):
                self.metrics.counts['failed_actions'] += 1
                self.settings.status.setText('Desktop unavailable; action cancelled')

    def actions_ready(self):
        return bool(
            self.demo
            or (
                self.config.get('actuation_enabled')
                and self.calibrated
                and self.browser_verified
                and self.bridge.connected
            )
        )

    def tick(self):
        if self.stopping:
            return
        now = time.monotonic()
        if self.demo:
            targets = self.demo.targets()
            self.engine.context('demo', targets, now)
            point = self.demo_point or QCursor.pos()
            self.engine.observe(GazeSample(now, point.x(), point.y(), True), now)
        while not self.bridge.incoming.empty():
            message = self.bridge.incoming.get_nowait()
            kind = message.get('kind')
            if kind == 'command':
                self.handle_command(message.get('name'), message.get('reason', 'Cancelled'))
            elif kind == 'targets':
                try:
                    targets = [TargetCandidate.from_dict(value) for value in message['targets']]
                    self.engine.context(
                        message['window'], targets, message['timestamp'], message['available']
                    )
                    if targets and message['available']:
                        self.browser_verified = True
                except (KeyError, ValueError, TypeError):
                    self.cancel('Invalid target information')
            elif kind == 'context':
                if message['window'] != self.engine.window:
                    self.engine.context(message['window'], [], now, False)
                geometry = message['geometry']
                if geometry != self.geometry:
                    self.cancel('Display configuration changed')
                    self.geometry = geometry
                    if self.started or self.checking_camera:
                        self.start_tracker()
            elif kind in ('disconnected', 'unavailable'):
                self.cancel(message.get('reason', 'Desktop helper disconnected'))
                self.settings.status.setText(message.get('reason', 'Desktop helper disconnected'))
            elif kind == 'result':
                self.metrics.counts[
                    'successful_actions' if message['success'] else 'failed_actions'
                ] += 1
                self.metrics.dispatch_latencies.append(message['latency_ms'])
                if not message['success']:
                    self.status_notice = ('Target changed or unavailable · no action sent', now + 3)
                    self.tray.setToolTip(self.status_notice[0])
            elif kind == 'scroll_result' and not message['success']:
                self.cancel('Use page keys here')
        self.engine.tick(now)
        if not self.demo and not self.bridge.connected:
            self.engine.cancel('Desktop helper unavailable')
        self.dispatcher.enabled = self.actions_ready()
        self.settings.enable_actions.setEnabled(
            bool(self.demo or (self.calibrated and self.browser_verified and self.bridge.connected))
        )
        self.update_view(now)

    def update_view(self, now):
        view = self.engine.view()
        view['preview_only'] = not self.actions_ready()
        if view['ready'] and view['preview_only']:
            view['message'] = 'Release to close preview'
        if (
            self.last_view
            and self.last_view['active']
            and not view['active']
            and self.engine.session
            and self.engine.session.cancelled
        ):
            self.bridge.send({'kind': 'reset', 'cancel': True})
        selected = view['selected']['identity'] if view['selected'] else None
        if selected and selected != self.last_selected and self.last_selected is not None:
            self.metrics.counts['target_switches'] += 1
        self.last_selected = selected
        if view['ready'] and not self.was_ready and self.press_time is not None:
            self.metrics.acquisition_latencies.append((now - self.press_time) * 1000)
            self.was_ready = True
        if self.preview:
            self.preview.set_view(view)
        if self.bridge.connected and (view != self.last_view or now - self.last_send >= 0.1):
            sample = self.engine.sample
            held = bool(
                self.engine.session
                and self.engine.session.held
                and not self.engine.session.cancelled
            )
            self.bridge.send(
                {
                    'kind': 'preview',
                    'view': view,
                    'held': held,
                    'gaze': [sample.x, sample.y] if held else None,
                    'enabled': self.dispatcher.enabled,
                    'high_contrast': self.config.get('high_contrast'),
                    'reduced_motion': self.config.get('reduced_motion'),
                }
            )
            if (
                self.args.baseline
                and held
                and self.dispatcher.enabled
                and sample.fresh(now, self.engine.maximum_age)
            ):
                self.bridge.send(
                    {'kind': 'baseline_move', 'x': sample.x, 'y': sample.y, 'timestamp': now}
                )
            self.last_send = now
        self.last_view = view
        self.settings.diagnostics.setText(
            f'Capture: {self.fps:.1f} fps · frame age: {self.frame_age:.0f} ms\n'
            f'Validation error (95%): {self.quality.get("p95_error_px", 0):.0f} px\n'
            f'Selection attempts: {self.metrics.counts["attempts"]} · '
            f'confirmed actions: {self.metrics.counts["successful_actions"]}'
        )
        if self.demo:
            self.settings.status.setText('Local playground · actions stay inside this window')
        elif self.calibrated and self.bridge.connected and not self.camera_problem:
            if now < self.status_notice[1]:
                self.settings.status.setText(self.status_notice[0])
            elif not self.engine.sample.fresh(now, self.engine.maximum_age):
                self.settings.status.setText(
                    'Waiting for fresh tracking · blink normally or check camera framing'
                )
            else:
                self.settings.status.setText(
                    ('Confirmed actions enabled' if self.dispatcher.enabled else 'Preview only')
                    + ' · '
                    + view['message']
                )
        self.settings.status.setAccessibleDescription(self.settings.status.text())

    def start_tracker(self):
        if self.args.demo or not self.geometry:
            return
        if self.worker.state() != QProcess.NotRunning:
            self.stop_tracker(restart=True)
            return
        self.launch_tracker()

    def launch_tracker(self):
        if self.stopping or self.args.demo or not self.geometry:
            return
        self.calibrated = False
        self.camera_problem = False
        self.tracking_failure = ''
        self.worker_buffer.clear()
        self.screen = next(
            (s for s in self.app.screens() if s.name() == self.geometry['name']),
            self.app.primaryScreen(),
        )
        self.bridge.send({'kind': 'monitor', 'name': self.geometry['name']})
        self.stopping_worker = False
        self.worker_generation += 1
        self.worker.start(
            sys.executable,
            [
                '-m',
                'eyecursor.tracking_worker',
                '--camera',
                str(self.config.get('camera_index')),
                '--geometry',
                json.dumps(self.geometry),
                '--cutoff',
                str(self.config.get('smoothing_min_cutoff')),
                '--beta',
                str(self.config.get('smoothing_beta')),
            ]
            + (['--check-only'] if not self.started else []),
        )

    def worker_command(self, name, **data):
        if self.worker.state() == QProcess.Running:
            self.worker.write((json.dumps({'name': name, **data}) + '\n').encode())

    def read_worker(self):
        if self.stopping_worker:
            self.worker.readAllStandardOutput()
            return
        self.worker_buffer.extend(bytes(self.worker.readAllStandardOutput()))
        if len(self.worker_buffer) > 65536:
            self.tracking_error('Invalid tracker output')
            self.stop_tracker()
            return
        while b'\n' in self.worker_buffer:
            line, _, remaining = self.worker_buffer.partition(b'\n')
            self.worker_buffer[:] = remaining
            try:
                message = json.loads(line)
                kind = message['kind']
                if kind == 'sample':
                    self.engine.observe(GazeSample(**message['sample']), time.monotonic())
                elif kind == 'calibration':
                    if not self.calibration.is_active:
                        self.calibration.begin(self.screen)
                    self.calibration.update_progress(message['progress'])
                elif kind == 'calibrated':
                    self.calibrated = True
                    self.quality = message['quality']
                    self.calibration.close_ui()
                    self.settings.hide()
                    self.settings.start_button.setText('Start Sonar')
                elif kind == 'camera_status':
                    self.camera_problem = message.get('state') in ('blank', 'unavailable')
                    if not self.calibration.is_active:
                        self.settings.status.setText(message['message'])
                        self.settings.start_button.setText(
                            'Retry camera check'
                            if self.camera_problem and self.started
                            else 'Start Sonar'
                        )
                elif kind == 'metrics':
                    self.fps, self.frame_age = message['fps'], message['frame_age_ms']
                    self.metrics.frame_ages.append(self.frame_age)
                elif kind == 'error':
                    self.tracking_error(message['message'])
                elif kind == 'status':
                    self.settings.status.setText(message['message'])
            except (ValueError, TypeError, KeyError):
                continue  # Dependency informational stdout is not an event.

    def tracking_error(self, reason):
        self.tracking_failure = reason
        self.camera_problem = True
        self.calibrated = False
        self.cancel(reason)
        self.settings.status.setText(reason)
        if self.calibration.is_active:
            self.calibration.set_error(reason)

    def desktop_error(self, reason):
        self.cancel(reason)
        self.settings.status.setText(reason)

    def helper_error(self):
        text = bytes(self.helper.readAllStandardError()).decode(errors='replace').strip()
        if text:
            self.settings.diagnostics.setText(text[-1000:])

    def worker_error(self):
        text = bytes(self.worker.readAllStandardError()).decode(errors='replace').strip()
        if text:
            self.settings.diagnostics.setText(text[-1000:])

    def helper_finished(self, *_):
        if not self.stopping:
            self.desktop_error(
                'Native desktop helper unavailable. See diagnostics or run --doctor.'
            )

    def worker_finished(self, *_):
        if self.pending_restart and not self.stopping:
            self.pending_restart = False
            QTimer.singleShot(0, self.launch_tracker)
        elif not self.stopping and not self.stopping_worker and not self.tracking_failure:
            self.tracking_error('Camera tracker stopped. Retry the camera check.')

    def check_camera(self):
        if self.args.demo:
            self.settings.status.setText('The playground uses the mouse as simulated gaze')
            return
        self.checking_camera = True
        self.started = False
        self.calibrated = False
        self.cancel('Checking camera')
        self.calibration.close_ui()
        self.settings.status.setText('Checking camera · your face will not be displayed')
        self.settings.start_button.setText('Start Sonar')
        self.settings.show()
        self.start_tracker()

    def start_sonar(self):
        self.started = True
        self.settings.enable_actions.setChecked(True)
        if self.engine.paused:
            self.toggle_pause()
        self.settings.status.setText('Checking your camera before calibration')
        self.recalibrate()

    def recalibrate(self):
        self.cancel('Calibrating')
        if self.args.demo:
            self.settings.status.setText(
                'Playground simulates gaze; start normally for camera calibration'
            )
            return
        self.calibrated = False
        self.started = True
        self.calibration.close_ui()
        self.settings.show()
        if self.worker.state() == QProcess.Running and not self.camera_problem:
            self.worker_command('calibrate')
        else:
            self.start_tracker()

    def cancel_calibration(self):
        self.cancel('Calibration stopped')
        self.stop_tracker()
        self.started = self.checking_camera = False
        self.settings.start_button.setText('Start Sonar')
        self.calibration.close_ui()
        self.settings.show()
        self.settings.status.setText('Calibration stopped · retry when ready')

    def stop_tracker(self, restart=False, blocking=False):
        self.stopping_worker = True
        self.calibrated = False
        self.pending_restart = restart
        if self.worker.state() != QProcess.NotRunning:
            self.worker_command('stop')
            if blocking:
                if not self.worker.waitForFinished(1200):
                    self.worker.terminate()
                    if not self.worker.waitForFinished(500):
                        self.worker.kill()
                        self.worker.waitForFinished(500)
            else:
                generation = self.worker_generation

                def signal_if_current(method):
                    if (
                        self.worker_generation == generation
                        and self.worker.state() != QProcess.NotRunning
                    ):
                        getattr(self.worker, method)()

                QTimer.singleShot(1000, lambda: signal_if_current('terminate'))
                QTimer.singleShot(2000, lambda: signal_if_current('kill'))

    def smoke_begin(self):
        bounds = self.demo.targets()[0].bounds
        self.demo_point = QPoint(
            int(bounds.x + bounds.width / 2), int(bounds.y + bounds.height / 2)
        )
        self.tick()
        self.handle_command('begin')
        QTimer.singleShot(240, self.smoke_finish)

    def smoke_finish(self):
        self.tick()
        self.update_view(time.monotonic())
        screenshot = self.demo.grab()
        screenshot.save('/tmp/eyecursor-sonar-demo.png')
        self.handle_command('end')
        print(
            json.dumps(
                {
                    'demo_activations': self.demo.activations,
                    'view': self.engine.view(),
                    'metrics': self.metrics.report(),
                }
            ),
            flush=True,
        )
        self.args.smoke_failed = self.demo.activations != 1
        self.shutdown()

    def shutdown(self):
        if self.stopping:
            return
        self.stopping = True
        self.dispatcher.enabled = False
        self.app.removeEventFilter(self)
        self.timer.stop()
        self.cancel('Closing')
        self.stop_tracker(blocking=True)
        self.bridge.close()
        if self.helper.state() != QProcess.NotRunning:
            if not self.helper.waitForFinished(700):
                self.helper.terminate()
                if not self.helper.waitForFinished(500):
                    self.helper.kill()
                    self.helper.waitForFinished(500)
        if self.save_timer.isActive():
            self.save_timer.stop()
            self.save_settings()
        if self.args.benchmark_output:
            self.metrics.save(self.args.benchmark_output)
        self.tray.hide()
        self.calibration.close_ui()
        if self.preview:
            self.preview.hide()
        self.app.quit()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--demo', action='store_true', help='Local playground with simulated gaze')
    parser.add_argument('--headless', action='store_true')
    parser.add_argument(
        '--smoke', action='store_true', help='Run a local one-action integration check'
    )
    parser.add_argument(
        '--baseline', action='store_true', help='Experimental held gaze-pointer comparison'
    )
    parser.add_argument(
        '--enable-actions',
        action='store_true',
        help='Enable confirmed actions after runtime readiness gates',
    )
    parser.add_argument('--config', type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument('--socket', type=Path, default=DEFAULT_SOCKET)
    parser.add_argument('--benchmark-output', type=Path)
    args = parser.parse_args()
    if args.smoke and not args.demo:
        parser.error('--smoke requires --demo')
    if args.headless:
        os.environ['QT_QPA_PLATFORM'] = 'offscreen'
        os.environ['QT_QPA_PLATFORMTHEME'] = ''
        os.environ['QT_STYLE_OVERRIDE'] = 'Fusion'
    app = QApplication([sys.argv[0]])
    app.setQuitOnLastWindowClosed(False)
    app.setApplicationName('Eyecursor Sonar')
    controller = Controller(app, args)
    for signum in (signal.SIGINT, signal.SIGTERM):
        signal.signal(signum, lambda *_: QTimer.singleShot(0, controller.shutdown))
    app.aboutToQuit.connect(controller.shutdown)
    if args.headless and not args.demo:
        QTimer.singleShot(250, controller.shutdown)
    result = app.exec()
    return 1 if getattr(args, 'smoke_failed', False) else result


if __name__ == '__main__':
    raise SystemExit(main())
