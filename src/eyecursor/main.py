#!/usr/bin/env python3

# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Eyecursor Sonar: quiet reading, held preview, one deliberate activation."""

import argparse
import json
import os
import signal
import sys
import time
from collections.abc import Callable, Mapping
from dataclasses import asdict
from pathlib import Path
from typing import Any

from PySide6.QtCore import QEvent, QObject, QPoint, Qt, QTimer
from PySide6.QtGui import QCursor, QKeyEvent, QScreen
from PySide6.QtWidgets import QApplication

from eyecursor import paths
from eyecursor.bridge import DEFAULT_SOCKET, Bridge, MemoryBridge
from eyecursor.commands import HELD_KEYS, CommandRouter, qt_key_for
from eyecursor.config import DEFAULT_CONFIG_PATH, ConfigManager
from eyecursor.demo_ui import DemoPreview, DemoWindow
from eyecursor.desktop_link import DesktopLink
from eyecursor.metrics import Metrics
from eyecursor.presenter import (
    DiagnosticsModel,
    Presenter,
    StatusModel,
    make_tray,
    startup_status,
)
from eyecursor.sonar import ActionDispatcher, ActionIntent, GazeSample, SonarEngine, TargetCandidate
from eyecursor.tracker_process import TrackerProcess
from eyecursor.ui_calibration import CalibrationUI
from eyecursor.ui_overlay import SettingsOverlay

TICK_MS = 25
NOTICE_SECONDS = 3.0
PREVIEW_REFRESH_SECONDS = 0.1
SCREENSHOT_NAME = 'sonar-demo.png'


def _number(value: object, default: float = 0) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return default
    return float(value)


class Controller(QObject):
    """Wires the engine, desktop link, tracker, settings window and tray together."""

    def __init__(self, app: QApplication, args: argparse.Namespace) -> None:
        super().__init__()
        self.app, self.args = app, args
        self.config = ConfigManager(args.config)
        self.engine = SonarEngine(
            self.config.get('acquisition_ms'),
            self.config.get('hysteresis_ms'),
            self.config.get('sample_age_ms'),
            self.config.get('acquisition_radius'),
        )
        self.metrics = Metrics('baseline' if args.baseline else 'sonar')
        self.settings = SettingsOverlay(self.config)
        self.calibration = CalibrationUI()
        self.link = DesktopLink(args.socket, local=bool(args.demo or args.headless), parent=self)
        self.tracker = TrackerProcess(self)
        self.started = False
        self.checking_camera = False
        self.camera_problem = False
        self.tracking_failure = ''
        self.geometry: Mapping[str, Any] | None = None
        self.screen: QScreen | None = app.primaryScreen()
        self.calibrated = bool(args.demo)
        self.browser_verified = bool(args.demo)
        self.stopping = False
        self.last_view: dict[str, Any] | None = None
        self.last_send = 0.0
        self.fps = 0.0
        self.frame_age = 0.0
        self.quality: Mapping[str, Any] = {}
        self.status_notice: tuple[str, float] = ('', 0.0)
        self.startup_note = self.config.warning
        self.demo: DemoWindow | None = DemoWindow() if args.demo else None
        self.preview = DemoPreview(self.demo) if self.demo else None
        self.demo_point: QPoint | None = None
        self.smoke_failed = False
        self.failed = False
        self.dispatcher = ActionDispatcher(self.execute, enabled=bool(args.demo))
        self.router = CommandRouter(self)
        self.save_timer = QTimer(self)
        self.save_timer.setSingleShot(True)
        self.save_timer.timeout.connect(self.save_settings)
        self.tray = make_tray(
            self,
            [
                ('Comfort and controls', self.show_settings),
                ('Pause / resume', self.toggle_pause),
                ('Calibrate', self.recalibrate),
                ('Quit', self.shutdown),
            ],
            self.show_settings,
            '',
        )
        self.presenter = Presenter(self.settings, self.tray)
        self.trigger_key: int | None = None
        # --enable-actions opts in for this run only; the saved preference is unchanged.
        self.session_actions = bool(args.enable_actions)
        self.apply_trigger()
        self.connect_signals()
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.tick)
        self.timer.start(TICK_MS)
        app.installEventFilter(self)
        self.start_mode()
        if self.session_actions:
            blocked = self.settings.enable_actions.blockSignals(True)
            self.settings.enable_actions.setChecked(True)
            self.settings.enable_actions.blockSignals(blocked)

    def connect_signals(self) -> None:
        settings, calibration, tracker, link = (
            self.settings,
            self.calibration,
            self.tracker,
            self.link,
        )
        settings.start_requested.connect(self.start_sonar)
        settings.camera_check_requested.connect(self.check_camera)
        settings.setting_changed.connect(self.configure)
        settings.pause_requested.connect(self.toggle_pause)
        settings.recalibrate_requested.connect(self.recalibrate)
        settings.close_requested.connect(self.shutdown)
        calibration.pause_requested.connect(
            lambda value: self.worker_command('pause_calibration', value=value)
        )
        calibration.retry_requested.connect(self.recalibrate)
        calibration.cancel_requested.connect(self.cancel_calibration)
        tracker.sample.connect(self.on_sample)
        tracker.calibration.connect(self.on_calibration_progress)
        tracker.calibrated.connect(self.on_calibrated)
        tracker.camera_status.connect(self.on_camera_status)
        tracker.metrics.connect(self.on_metrics)
        tracker.status.connect(self.set_status)
        tracker.error.connect(self.tracking_error)
        tracker.diagnostics.connect(self.presenter.set_diagnostics)
        tracker.restart_ready.connect(self.launch_tracker)
        tracker.stopped_unexpectedly.connect(self.on_tracker_stopped)
        link.command.connect(self.handle_command)
        link.targets.connect(self.on_targets)
        link.targets_invalid.connect(lambda: self.cancel('Invalid target information'))
        link.context.connect(self.on_context)
        link.unavailable.connect(self.on_unavailable)
        link.action_result.connect(self.on_action_result)
        link.scroll_failed.connect(lambda: self.cancel('Use page keys here'))
        link.helper_failed.connect(self.desktop_error)
        link.diagnostics.connect(self.presenter.set_diagnostics)
        if self.demo:
            self.demo.closed.connect(self.shutdown)

    def start_mode(self) -> None:
        if self.demo:
            self.demo.show()
            if self.args.smoke:
                QTimer.singleShot(80, self.smoke_begin)
            return
        self.set_status(startup_status(self.config.warning, self.link.error))
        if self.args.headless:
            return
        self.settings.show()
        if not self.link.error:
            self.link.start_helper(self.args.socket)

    @property
    def bridge(self) -> Bridge | MemoryBridge:
        return self.link.bridge

    # Trigger key -------------------------------------------------------------------------

    def apply_trigger(self) -> None:
        """Make labels and local key handling follow the configured trigger key."""
        key = str(self.config.get('trigger_key'))
        self.trigger_key = qt_key_for(key)
        label = 'Space' if self.demo else key
        self.engine.trigger_label = label
        self.presenter.set_trigger(label)

    def eventFilter(self, watched: QObject, event: QEvent) -> bool:
        # Real global input uses compositor bindings. The playground and settings
        # also support local keyboard events without grabbing another app's focus.
        if (
            self.stopping
            or not isinstance(event, QKeyEvent)
            or event.type() not in (QEvent.Type.KeyPress, QEvent.Type.KeyRelease)
            or event.isAutoRepeat()
        ):
            return False
        pressed = event.type() == QEvent.Type.KeyPress
        key = event.key()
        if key == self.trigger_key or (
            self.demo and key == Qt.Key.Key_Space and not self.calibration.is_active
        ):
            self.handle_command('begin' if pressed else 'end')
            return True
        session = self.engine.session
        if pressed and session and session.held and key in HELD_KEYS:
            self.handle_command(HELD_KEYS[key])
            return True
        return False

    # Settings ----------------------------------------------------------------------------

    def configure(self, key: str, value: object) -> None:
        try:
            self.config.set(key, value)
        except ValueError as exc:
            self.set_status(str(exc))
            return
        if key == 'actuation_enabled':
            self.session_actions = False  # an explicit choice in the window replaces the flag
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
        if key == 'trigger_key':
            self.apply_trigger()
        if key == 'camera_index' and self.geometry and (self.started or self.checking_camera):
            self.start_tracker()

    def save_settings(self) -> None:
        try:
            self.config.save()
        except OSError as exc:
            self.set_status(f'Settings could not be saved: {exc}')

    def set_status(self, text: str) -> None:
        self.presenter.set_status(text)

    # CommandHost -------------------------------------------------------------------------

    def notify(self, text: str) -> None:
        self.set_status(text)

    def send(self, message: Mapping[str, Any]) -> bool:
        return self.link.send(message)

    def scroll_interval(self) -> float:
        return float(self.config.get('scroll_interval_ms')) / 1000

    def show_settings(self) -> None:
        self.settings.show()

    def cancel(self, reason: str = 'Cancelled') -> None:
        session = self.engine.session
        if session and session.held and not session.cancelled:
            self.metrics.counts['cancellations'] += 1
        self.engine.cancel(reason)
        self.link.send({'kind': 'reset', 'cancel': True})

    def toggle_pause(self) -> None:
        self.cancel('Paused')
        self.engine.pause(not self.engine.paused)
        self.presenter.set_paused(self.engine.paused)

    def handle_command(self, name: str, reason: str = 'Cancelled') -> None:
        now = time.monotonic()
        if self.router.handle(name, reason, now):
            self.update_view(now)

    def execute(self, intent: ActionIntent) -> None:
        if self.demo:
            self.demo.buttons[int(intent.target.identity)].click()
            self.metrics.counts['successful_actions'] += 1
        elif not self.link.send({'kind': 'execute', **asdict(intent)}):
            self.metrics.counts['failed_actions'] += 1
            self.set_status('Desktop unavailable; action cancelled')

    def actions_ready(self) -> bool:
        return bool(
            self.demo
            or (
                (self.config.get('actuation_enabled') or self.session_actions)
                and self.calibrated
                and self.browser_verified
                and self.link.connected
            )
        )

    # Desktop link events -----------------------------------------------------------------

    def on_targets(
        self, window: str, targets: list[TargetCandidate], timestamp: float, available: bool
    ) -> None:
        self.engine.context(window, targets, timestamp, available)
        if targets and available:
            self.browser_verified = True

    def on_context(self, window: str, geometry: Mapping[str, Any]) -> None:
        if window != self.engine.window:
            self.engine.context(window, [], time.monotonic(), False)
        if geometry != self.geometry:
            self.cancel('Display configuration changed')
            self.geometry = geometry
            if self.started or self.checking_camera:
                self.start_tracker()

    def on_unavailable(self, reason: str) -> None:
        self.cancel(reason)
        self.set_status(reason)

    def on_action_result(self, success: bool, latency_ms: float) -> None:
        self.metrics.counts['successful_actions' if success else 'failed_actions'] += 1
        self.metrics.dispatch_latencies.append(latency_ms)
        if not success:
            self.status_notice = (
                'Target changed or unavailable · no action sent',
                time.monotonic() + NOTICE_SECONDS,
            )

    def desktop_error(self, reason: str) -> None:
        self.cancel(reason)
        self.set_status(reason)

    # Tick and view -----------------------------------------------------------------------

    def tick(self) -> None:
        if self.stopping:
            return
        now = time.monotonic()
        if self.demo:
            self.engine.context('demo', self.demo.targets(), now)
            point = self.demo_point or QCursor.pos()
            self.engine.observe(GazeSample(now, point.x(), point.y(), True), now)
        self.link.poll()
        self.engine.tick(now)
        if not self.demo and not self.link.connected:
            self.engine.cancel('Desktop helper unavailable')
        self.dispatcher.enabled = self.actions_ready()
        self.presenter.set_actions_available(
            bool(self.demo or (self.calibrated and self.browser_verified and self.link.connected))
        )
        self.update_view(now)

    def current_view(self) -> dict[str, Any]:
        view = self.engine.view()
        view['preview_only'] = not self.actions_ready()
        if view['ready'] and view['preview_only']:
            view['message'] = 'Release to close preview'
        return view

    def update_view(self, now: float) -> None:
        view = self.current_view()
        last = self.last_view
        if (
            last
            and last['active']
            and not view['active']
            and self.engine.session
            and self.engine.session.cancelled
        ):
            self.link.send({'kind': 'reset', 'cancel': True})
        self.router.observe_view(view, now)
        high_contrast = bool(self.config.get('high_contrast'))
        if self.preview:
            self.preview.set_view(view, high_contrast)
        if self.link.connected and (
            view != last or now - self.last_send >= PREVIEW_REFRESH_SECONDS
        ):
            self.send_preview(view, now, high_contrast)
        self.last_view = view
        self.presenter.render(self.status_model(view, now), self.diagnostics_model())

    def send_preview(self, view: dict[str, Any], now: float, high_contrast: bool) -> None:
        sample, session = self.engine.sample, self.engine.session
        held = bool(session and session.held and not session.cancelled)
        self.link.send(
            {
                'kind': 'preview',
                'view': view,
                'held': held,
                'gaze': [sample.x, sample.y] if held else None,
                'enabled': self.dispatcher.enabled,
                'high_contrast': high_contrast,
                'reduced_motion': self.config.get('reduced_motion'),
            }
        )
        if (
            self.args.baseline
            and held
            and self.dispatcher.enabled
            and sample.fresh(now, self.engine.maximum_age)
        ):
            self.link.send(
                {'kind': 'baseline_move', 'x': sample.x, 'y': sample.y, 'timestamp': now}
            )
        self.last_send = now

    def status_model(self, view: Mapping[str, Any], now: float) -> StatusModel:
        text, until = self.status_notice
        return StatusModel(
            demo=bool(self.demo),
            calibrated=self.calibrated,
            connected=self.link.connected,
            camera_problem=self.camera_problem,
            sample_fresh=self.engine.sample.fresh(now, self.engine.maximum_age),
            actions_enabled=self.dispatcher.enabled,
            message=str(view['message']),
            notice=text if now < until else '',
            startup_note=self.startup_note,
        )

    def diagnostics_model(self) -> DiagnosticsModel:
        counts = self.metrics.counts
        return DiagnosticsModel(
            fps=self.fps,
            frame_age_ms=self.frame_age,
            p95_error_px=_number(self.quality.get('p95_error_px')),
            attempts=counts['attempts'],
            confirmed=counts['successful_actions'],
        )

    # Tracker -----------------------------------------------------------------------------

    def start_tracker(self) -> None:
        if self.args.demo or not self.geometry:
            return
        if not self.tracker.is_idle():
            self.stop_tracker(restart=True)
            return
        self.launch_tracker()

    def launch_tracker(self) -> None:
        geometry = self.geometry
        if self.stopping or self.args.demo or not geometry:
            return
        self.calibrated = False
        self.camera_problem = False
        self.tracking_failure = ''
        self.screen = next(
            (s for s in self.app.screens() if s.name() == geometry['name']),
            self.app.primaryScreen(),
        )
        self.link.send({'kind': 'monitor', 'name': geometry['name']})
        self.tracker.start(
            camera=self.config.get('camera_index'),
            geometry=geometry,
            cutoff=self.config.get('smoothing_min_cutoff'),
            beta=self.config.get('smoothing_beta'),
            check_only=not self.started,
        )

    def stop_tracker(self, restart: bool = False, blocking: bool = False) -> None:
        self.calibrated = False
        self.tracker.stop(restart=restart, blocking=blocking)

    def worker_command(self, name: str, **data: Any) -> None:
        self.tracker.send(name, **data)

    def on_sample(self, sample: GazeSample) -> None:
        self.engine.observe(sample, time.monotonic())

    def on_calibration_progress(self, progress: Mapping[str, Any]) -> None:
        if not self.calibration.is_active:
            self.calibration.begin(self.screen)
        self.calibration.update_progress(progress)

    def on_calibrated(self, quality: Mapping[str, Any]) -> None:
        self.calibrated = True
        self.quality = quality
        self.calibration.close_ui()
        self.settings.hide()
        self.presenter.set_start_label('Start Sonar')
        if quality.get('reduced_accuracy'):
            error = _number(quality.get('p95_error_px'))
            text = (
                f'Calibrated with reduced accuracy ({error:.0f} px): previews may land on a '
                'neighbour; Tab moves to the right one. Calibrate again for better accuracy.'
            )
            self.set_status(text)
            self.status_notice = (text, time.monotonic() + NOTICE_SECONDS)
            # The settings window has just closed, so also show a desktop notification.
            show = getattr(self.tray, 'showMessage', None)
            if callable(show):
                show('Eyecursor Sonar', text)

    def on_camera_status(self, state: str, message: str) -> None:
        self.camera_problem = state in ('blank', 'unavailable')
        if not self.calibration.is_active:
            self.set_status(message)
            self.presenter.set_start_label(
                'Retry camera check' if self.camera_problem and self.started else 'Start Sonar'
            )

    def on_metrics(self, fps: float, frame_age_ms: float) -> None:
        self.fps, self.frame_age = fps, frame_age_ms
        self.metrics.frame_ages.append(frame_age_ms)

    def on_tracker_stopped(self) -> None:
        if not self.stopping and not self.tracking_failure:
            self.tracking_error('Camera tracker stopped. Retry the camera check.')

    def tracking_error(self, reason: str) -> None:
        self.tracking_failure = reason
        self.camera_problem = True
        self.calibrated = False
        self.cancel(reason)
        self.set_status(reason)
        if self.calibration.is_active:
            self.calibration.set_error(reason)

    # User flows --------------------------------------------------------------------------

    def check_camera(self) -> None:
        if self.args.demo:
            self.set_status('The playground uses the mouse as simulated gaze')
            return
        self.checking_camera = True
        self.started = False
        self.calibrated = False
        self.cancel('Checking camera')
        self.calibration.close_ui()
        self.set_status('Checking camera · your face will not be displayed')
        self.presenter.set_start_label('Start Sonar')
        self.settings.show()
        self.start_tracker()

    def start_sonar(self) -> None:
        # Confirmed actions stay governed by the saved "Enable confirmed actions" preference.
        self.started = True
        if self.engine.paused:
            self.toggle_pause()
        self.set_status('Checking your camera before calibration')
        self.recalibrate()

    def recalibrate(self) -> None:
        self.cancel('Calibrating')
        if self.args.demo:
            self.set_status('Playground simulates gaze; start normally for camera calibration')
            return
        self.calibrated = False
        self.started = True
        self.calibration.close_ui()
        self.settings.show()
        if self.tracker.is_running() and not self.camera_problem:
            self.worker_command('calibrate')
        else:
            self.start_tracker()

    def cancel_calibration(self) -> None:
        self.cancel('Calibration stopped')
        self.stop_tracker()
        self.started = self.checking_camera = False
        self.presenter.set_start_label('Start Sonar')
        self.calibration.close_ui()
        self.settings.show()
        self.set_status('Calibration stopped · retry when ready')

    # Smoke test and shutdown -------------------------------------------------------------

    def smoke_begin(self) -> None:
        demo = self.demo
        if demo is None:
            return
        bounds = demo.targets()[0].bounds
        self.demo_point = QPoint(
            int(bounds.x + bounds.width / 2), int(bounds.y + bounds.height / 2)
        )
        self.tick()
        self.handle_command('begin')
        QTimer.singleShot(240, self.smoke_finish)

    def smoke_finish(self) -> None:
        demo = self.demo
        if demo is None:
            return
        self.tick()
        self.update_view(time.monotonic())
        self.save_screenshot(demo)
        self.handle_command('end')
        print(
            json.dumps(
                {
                    'demo_activations': demo.activations,
                    'view': self.engine.view(),
                    'metrics': self.metrics.report(),
                }
            ),
            flush=True,
        )
        self.smoke_failed = demo.activations != 1
        self.shutdown()

    @staticmethod
    def save_screenshot(demo: DemoWindow) -> None:
        try:
            directory = paths.cache_dir()
            directory.mkdir(parents=True, exist_ok=True)
            demo.grab().save(str(directory / SCREENSHOT_NAME))
        except OSError as exc:
            print(f'Smoke screenshot could not be saved: {exc}', file=sys.stderr)

    def save_metrics(self) -> None:
        if not self.args.benchmark_output:
            return
        try:
            self.metrics.save(self.args.benchmark_output)
        except OSError as exc:
            self.failed = True
            print(f'Benchmark metrics could not be saved: {exc}', file=sys.stderr)

    def shutdown(self) -> None:
        """Stop everything; every step is isolated so the application always quits."""
        if self.stopping:
            return
        self.stopping = True
        steps: list[Callable[[], object]] = [
            lambda: setattr(self.dispatcher, 'enabled', False),
            lambda: self.app.removeEventFilter(self),
            self.timer.stop,
            lambda: self.cancel('Closing'),
            self.tracker.close,
            self.link.close,
            self.flush_settings,
            self.save_metrics,
            self.tray.hide,
            self.calibration.close_ui,
            lambda: self.preview.hide() if self.preview else None,
        ]
        for step in steps:
            try:
                step()
            except Exception as exc:  # one failed step must not block quitting
                print(f'Shutdown step failed: {type(exc).__name__}: {exc}', file=sys.stderr)
        self.app.quit()

    def flush_settings(self) -> None:
        if self.save_timer.isActive():
            self.save_timer.stop()
            self.save_settings()


def build_parser() -> argparse.ArgumentParser:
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
        help='Enable confirmed actions for this run, after the readiness gates pass '
        '(the saved preference is not changed)',
    )
    parser.add_argument('--config', type=Path, default=DEFAULT_CONFIG_PATH)
    parser.add_argument('--socket', type=Path, default=DEFAULT_SOCKET)
    parser.add_argument('--benchmark-output', type=Path)
    return parser


def main() -> int:
    parser = build_parser()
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
    return 1 if controller.smoke_failed or controller.failed else result


if __name__ == '__main__':
    raise SystemExit(main())
