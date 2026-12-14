#!/usr/bin/env python3

# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""System-Python Wayland overlay and AT-SPI action boundary."""

import argparse
import contextlib
import json
import queue
import signal
import socket
import sys
import threading
import time
from ctypes import CDLL
from dataclasses import asdict
from typing import Any, TypeGuard

from eyecursor.actuator import NativeActuator
from eyecursor.bridge import DEFAULT_SOCKET, MAX_PACKET, packet, valid_version
from eyecursor.hyprland import Hyprland
from eyecursor.targets import AccessibleTargets


def warn(text: str) -> None:
    """Report a recoverable problem on stderr (the application shows the helper's stderr)."""
    print(f'eyecursor-helper: {text}', file=sys.stderr, flush=True)


def number(value: object) -> TypeGuard[float]:
    """True for a real (non-bool) number."""
    return isinstance(value, int | float) and not isinstance(value, bool)


def doctor() -> int:
    """Print a diagnostic report; exit status 0 only when the compositor answers."""
    result: dict[str, str] = {'system_python': sys.version.split()[0]}
    try:
        # Load before GTK/libwayland so Layer Shell can intercept surface creation.
        # See upstream examples/simple-example.py; GI import order alone is insufficient.
        CDLL('libgtk4-layer-shell.so.0')
        import gi

        for name, version in [('Atspi', '2.0'), ('Gtk', '4.0'), ('Gtk4LayerShell', '1.0')]:
            try:
                gi.require_version(name, version)
                __import__('gi.repository', fromlist=[name])
                result[name] = 'available'
            except (ValueError, ImportError) as exc:
                result[name] = str(exc)
        import cairo

        result['cairo'] = cairo.cairo_version_string()
    except (ImportError, OSError) as exc:
        result['native_libraries'] = str(exc)
    try:
        result['compositor'] = 'available' if Hyprland().query('monitors') else 'no monitors'
    except (OSError, ValueError, RuntimeError) as exc:
        result['compositor'] = f'unavailable: {exc}'
    print(json.dumps(result, indent=2))
    return 0 if result.get('compositor') == 'available' else 1


def main() -> int:
    """Run the overlay helper until the controller disconnects."""
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--socket', default=str(DEFAULT_SOCKET))
    parser.add_argument('--doctor', action='store_true')
    parser.add_argument('--owner-pid', type=int, default=0)
    args = parser.parse_args()
    if args.doctor:
        return doctor()
    CDLL('libgtk4-layer-shell.so.0')
    import gi

    gi.require_version('Gtk', '4.0')
    gi.require_version('Gtk4LayerShell', '1.0')
    import cairo
    from gi.repository import Gdk, Gio, GLib, GObject, Gtk
    from gi.repository import Gtk4LayerShell as Layer

    from eyecursor.sonar_paint import paint

    if not Gtk.init_check():
        print('Native display unavailable', flush=True)
        return 1
    if not Layer.is_supported():
        print('Wayland Layer Shell unavailable', flush=True)
        return 1
    compositor = Hyprland()
    provider = AccessibleTargets()
    client = socket.socket(socket.AF_UNIX)
    client.settimeout(0.2)
    client.connect(args.socket)
    client.sendall(packet({'kind': 'hello', 'role': 'desktop'}))
    inbox: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=64)
    done = threading.Event()
    signal.signal(signal.SIGTERM, lambda *_: done.set())
    signal.signal(signal.SIGINT, lambda *_: done.set())
    send_lock = threading.Lock()

    def send(message: dict[str, Any]) -> None:
        try:
            with send_lock:
                client.sendall(packet(message))
        except (OSError, ValueError):
            done.set()

    def receive() -> None:
        buffer = bytearray()
        while not done.is_set():
            try:
                data = client.recv(65536)
                if not data:
                    break
                buffer.extend(data)
                if len(buffer) > MAX_PACKET:
                    break
                while b'\n' in buffer:
                    raw, _, remaining = buffer.partition(b'\n')
                    buffer[:] = remaining
                    try:
                        value = json.loads(raw)
                    except (ValueError, RecursionError):
                        warn('ignored a malformed packet')
                        continue
                    if not isinstance(value, dict):
                        warn('ignored a packet that is not an object')
                        continue
                    if not valid_version(value.get('version')):
                        raise ValueError('Protocol mismatch')
                    inbox.put_nowait(value)
            except TimeoutError:
                continue
            except (OSError, ValueError, queue.Full):
                break
        done.set()

    reader = threading.Thread(target=receive, name='eyecursor-native-ipc', daemon=True)
    reader.start()
    application = Gtk.Application(
        application_id='org.eyecursor.Sonar', flags=Gio.ApplicationFlags.NON_UNIQUE
    )
    state: dict[str, Any] = {
        'view': {},
        'window': {},
        'last_packet': time.monotonic(),
        'last_action': 0,
        'gaze': None,
        'enabled': False,
        'high_contrast': False,
        'held': False,
        'last_scan': 0,
        'cursor': None,
        'monitor': None,
        'origin': (0, 0),
        'cancel_at': 0,
        'reduced_motion': True,
        'shown_at': 0,
    }
    scan_requests: queue.Queue[tuple[dict[str, Any], Any]] = queue.Queue(maxsize=1)
    scan_results: queue.Queue[tuple[Any, ...]] = queue.Queue(maxsize=1)

    action_requests: queue.Queue[tuple[dict[str, Any], Any]] = queue.Queue(maxsize=8)
    actuator = NativeActuator(provider, compositor)

    def discover() -> None:
        while not done.is_set():
            while not action_requests.empty():
                message, expected_cursor = action_requests.get_nowait()
                try:
                    if message['kind'] == 'scroll':
                        fresh_window = compositor.query('activewindow')
                        success = bool(
                            state['enabled']
                            and state['held']
                            and state['cancel_at'] < message['timestamp']
                            and 0 <= time.monotonic() - message['timestamp'] <= 0.15
                            and fresh_window.get('address') == message.get('window')
                            and not provider.editable_focused()
                            and compositor.scroll_page(int(message['direction']), fresh_window)
                        )
                    else:
                        success = actuator.execute(
                            message,
                            lambda: state['enabled'] and not done.is_set(),
                            lambda: state['cancel_at'],
                            expected_cursor,
                        )
                except (OSError, ValueError, KeyError, TypeError, AttributeError):
                    success = False
                stamp = message.get('timestamp')
                send(
                    {
                        'kind': 'scroll_result' if message.get('kind') == 'scroll' else 'result',
                        'success': success,
                        'latency_ms': (time.monotonic() - stamp) * 1000 if number(stamp) else 0,
                    }
                )
            try:
                window, gaze = scan_requests.get(timeout=0.02)
            except queue.Empty:
                continue
            targets, available = provider.discover(window, gaze)
            result = (window, targets, available, time.monotonic(), provider.last_error)
            try:
                scan_results.put_nowait(result)
            except queue.Full:
                with contextlib.suppress(queue.Empty):
                    scan_results.get_nowait()
                scan_results.put_nowait(result)

    # AT-SPI calls are isolated from drawing; no blocking tree walk on the GTK thread.
    scanner = threading.Thread(target=discover, name='eyecursor-accessibility', daemon=True)
    scanner.start()

    def activate(app: Any) -> None:
        window = Gtk.Window(application=app)
        Layer.init_for_window(window)
        Layer.set_namespace(window, 'eyecursor-sonar')
        Layer.set_layer(window, Layer.Layer.OVERLAY)
        Layer.set_keyboard_mode(window, Layer.KeyboardMode.NONE)
        Layer.set_exclusive_zone(window, 0)
        for edge in (Layer.Edge.TOP, Layer.Edge.BOTTOM, Layer.Edge.LEFT, Layer.Edge.RIGHT):
            Layer.set_anchor(window, edge, True)
        area = Gtk.DrawingArea()
        window.set_child(area)
        css = Gtk.CssProvider()
        css.load_from_data(b'window { background: transparent; }')
        Gtk.StyleContext.add_provider_for_display(
            Gdk.Display.get_default(), css, Gtk.STYLE_PROVIDER_PRIORITY_APPLICATION
        )

        def empty_input(*_: Any) -> None:
            surface = window.get_surface()
            if surface:
                surface.set_input_region(cairo.Region())

        window.connect('map', empty_input)
        area.set_draw_func(
            lambda _, cr, w, h: paint(
                cr, w, h, state['view'], state['origin'], state['high_contrast']
            )
        )

        def hide_and_reset(cancel: bool = True, force: bool = False) -> None:
            if cancel:
                state['cancel_at'] = time.monotonic()
            state['view'] = {}
            area.queue_draw()
            window.set_visible(False)
            if state['held'] or force:
                with contextlib.suppress(OSError):
                    compositor.reset_submap()
                state['held'] = False

        def tick() -> bool:
            now = time.monotonic()
            if done.is_set():
                hide_and_reset()
                app.quit()
                return False
            try:
                current = compositor.query('activewindow')
                cursor = compositor.query('cursorpos')
                monitors = compositor.query('monitors')
                if not monitors:
                    raise ValueError('No displays')
                monitor = state['monitor']
                selected = next((m for m in monitors if m.get('name') == monitor), monitors[0])
                geometry = {
                    'name': selected['name'],
                    'x': selected['x'],
                    'y': selected['y'],
                    'width': selected['width'] / selected['scale'],
                    'height': selected['height'] / selected['scale'],
                    'scale': selected['scale'],
                    'transform': selected.get('transform', 0),
                }
                if geometry['transform'] % 2:
                    geometry['width'], geometry['height'] = geometry['height'], geometry['width']
                state['origin'] = (geometry['x'], geometry['y'])
                old_cursor = state['cursor']
                if state['held'] and old_cursor and cursor != old_cursor:
                    send({'kind': 'command', 'name': 'cancel', 'reason': 'Physical pointer moved'})
                    hide_and_reset()
                state['cursor'] = cursor
                if current.get('address') != state['window'].get('address'):
                    hide_and_reset()
                state['window'] = current
                send(
                    {'kind': 'context', 'window': current.get('address', ''), 'geometry': geometry}
                )
                while not scan_results.empty():
                    scanned_window, targets, available, stamp, reason = scan_results.get_nowait()
                    if scanned_window.get('address') == current.get('address'):
                        send(
                            {
                                'kind': 'targets',
                                'window': current.get('address', ''),
                                'targets': [asdict(t) for t in targets],
                                'timestamp': stamp,
                                'available': available,
                                'reason': reason,
                            }
                        )
                if now - state['last_scan'] >= (0.18 if state['held'] else 0.35):
                    state['last_scan'] = now
                    if current.get('pid') != args.owner_pid and current.get(
                        'monitor'
                    ) == selected.get('id'):
                        with contextlib.suppress(queue.Full):
                            scan_requests.put_nowait((current.copy(), state['gaze']))
                    else:
                        send(
                            {
                                'kind': 'targets',
                                'window': current.get('address', ''),
                                'targets': [],
                                'timestamp': now,
                                'available': False,
                                'reason': 'Return to your browser to select',
                            }
                        )
                while not inbox.empty():
                    message = inbox.get_nowait()
                    state['last_packet'] = now
                    kind = message.get('kind')
                    if kind == 'preview':
                        view = message.get('view')
                        if not isinstance(view, dict):
                            warn('ignored a preview without a view object')
                            continue
                        if view.get('active') and not state['view'].get('active'):
                            state['shown_at'] = now
                        state['view'] = view
                        description = str(view.get('message', ''))
                        chosen = view.get('selected')
                        if isinstance(chosen, dict):
                            description += ': ' + str(chosen.get('label', ''))
                        if view.get('preview_only'):
                            description = 'Preview only · ' + description
                        accessible_text = GObject.Value()
                        accessible_text.init(GObject.TYPE_STRING)
                        accessible_text.set_string('Eyecursor · ' + description)
                        area.update_property([Gtk.AccessibleProperty.LABEL], [accessible_text])
                        state['held'] = bool(message.get('held'))
                        state['enabled'] = bool(message.get('enabled'))
                        gaze = message.get('gaze')
                        valid_gaze = (
                            isinstance(gaze, list | tuple)
                            and len(gaze) == 2
                            and all(number(v) for v in gaze)
                        )
                        state['gaze'] = gaze if valid_gaze else None
                        state['high_contrast'] = bool(message.get('high_contrast'))
                        state['reduced_motion'] = bool(message.get('reduced_motion', True))
                        window.set_visible(
                            bool(state['view'].get('active') or state['view'].get('notice'))
                        )
                        area.queue_draw()
                    elif kind == 'monitor':
                        state['monitor'] = message.get('name')
                        outputs = Gdk.Display.get_default().get_monitors()
                        for index in range(outputs.get_n_items()):
                            output = outputs.get_item(index)
                            if output.get_connector() == state['monitor']:
                                Layer.set_monitor(window, output)
                    elif kind == 'reset':
                        hide_and_reset(message.get('cancel', True), force=True)
                    elif kind == 'execute':
                        try:
                            action_requests.put_nowait((message, state['cursor']))
                        except queue.Full:
                            send({'kind': 'result', 'success': False, 'latency_ms': 0})
                    elif kind == 'scroll' and state['enabled'] and state['held']:
                        with contextlib.suppress(queue.Full):
                            action_requests.put_nowait((message, state['cursor']))
                    elif (
                        kind == 'baseline_move'
                        and state['enabled']
                        and state['held']
                        and all(number(message.get(key)) for key in ('timestamp', 'x', 'y'))
                        and 0 <= now - message['timestamp'] <= 0.15
                    ):
                        compositor.move(message['x'], message['y'])
                        state['cursor'] = compositor.query('cursorpos')
                if state['view'].get('active'):
                    opacity = (
                        1 if state['reduced_motion'] else min(1, (now - state['shown_at']) / 0.12)
                    )
                    area.set_opacity(opacity)
                    if opacity < 1:
                        area.queue_draw()
                if state['held'] and now - state['last_packet'] > 0.5:
                    hide_and_reset()
                    send({'kind': 'command', 'name': 'cancel', 'reason': 'Controller unavailable'})
            except (OSError, ValueError, KeyError, TypeError, AttributeError) as exc:
                hide_and_reset()
                send(
                    {'kind': 'unavailable', 'reason': f'Desktop unavailable: {type(exc).__name__}'}
                )
            return True

        GLib.timeout_add(40, tick)
        # No mapping during reading: the overlay exists only while requested.

    application.connect('activate', activate)
    try:
        application.run([])
    finally:
        done.set()
        client.close()
        reader.join(timeout=1)
        scanner.join(timeout=1)
        with contextlib.suppress(OSError):
            compositor.reset_submap()
    return 0


if __name__ == '__main__':
    raise SystemExit(main())
