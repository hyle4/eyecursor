# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""The system-Python helper, driven with fake GTK/AT-SPI against a real bridge socket.

The helper is one large ``main()``. Its GTK parts are replaced by mocks, but the IPC (a real
``Bridge`` over a real Unix socket), the receive/scan/action threads and the 40 ms tick are the
production code, so these tests check the protocol the controller depends on.
"""

import contextlib
import io
import json
import queue
import shutil
import sys
import tempfile
import time
import types
import unittest
from pathlib import Path
from types import SimpleNamespace
from typing import Any
from unittest.mock import MagicMock, patch

from eyecursor import desktop_helper
from eyecursor.actuator import NativeActuator
from eyecursor.bridge import Bridge
from eyecursor.sonar import Rect, TargetCandidate
from eyecursor.targets import AccessibleTargets
from test_targets_and_actuator import Node, TargetFixture, Vanishing

WINDOW = {'address': '0xaa', 'pid': 4242, 'monitor': 0, 'class': 'firefox'}
MONITOR = {'name': 'DP-1', 'id': 0, 'x': 10, 'y': 20, 'width': 3840, 'height': 2160, 'scale': 2.0}
TARGET = TargetCandidate('t1', '0xaa', 'rev', Rect(10, 10, 40, 20), 'Go')


class FakeCompositor:
    def __init__(self) -> None:
        self.replies: dict[str, Any] = {
            'activewindow': dict(WINDOW),
            'cursorpos': {'x': 1, 'y': 2},
            'monitors': [dict(MONITOR)],
        }
        self.moves: list[tuple[float, float]] = []
        self.scrolls: list[tuple[int, dict[str, Any]]] = []
        self.submap_resets = 0

    def query(self, name: str) -> Any:
        reply = self.replies[name]
        if isinstance(reply, Exception):
            raise reply
        return reply

    def move(self, x: float, y: float) -> bool:
        self.moves.append((x, y))
        return True

    def scroll_page(self, direction: int, window: dict[str, Any]) -> bool:
        self.scrolls.append((direction, window))
        return True

    def reset_submap(self) -> None:
        self.submap_resets += 1


class FakeProvider:
    last_error = ''

    def __init__(self) -> None:
        self.activated: list[TargetCandidate] = []
        self.editable = False

    def discover(self, window: dict[str, Any], gaze: Any = None) -> tuple[list[Any], bool]:
        return [TARGET], True

    def activate(self, target: TargetCandidate, window: dict[str, Any], permitted: Any) -> bool:
        ok = bool(permitted())
        if ok:
            self.activated.append(target)
        return ok

    def editable_focused(self) -> bool:
        return self.editable


def fake_gtk_modules() -> dict[str, Any]:
    repository = types.ModuleType('gi.repository')
    for name in ('Atspi', 'Gdk', 'Gio', 'GLib', 'GObject', 'Gtk', 'Gtk4LayerShell'):
        setattr(repository, name, MagicMock(name=name))
    repository.Gtk.init_check.return_value = True  # type: ignore[attr-defined]
    repository.Gtk4LayerShell.is_supported.return_value = True  # type: ignore[attr-defined]
    output = MagicMock()
    output.get_connector.return_value = 'DP-1'
    outputs = repository.Gdk.Display.get_default.return_value.get_monitors.return_value  # type: ignore[attr-defined]
    outputs.get_n_items.return_value = 1
    outputs.get_item.return_value = output
    gi = types.ModuleType('gi')
    gi.require_version = MagicMock()  # type: ignore[attr-defined]
    gi.repository = repository  # type: ignore[attr-defined]
    cairo = types.ModuleType('cairo')
    cairo.Region = MagicMock()  # type: ignore[attr-defined]
    cairo.cairo_version_string = lambda: '1.18.0'  # type: ignore[attr-defined]
    return {'gi': gi, 'gi.repository': repository, 'cairo': cairo}


class SmallHelpers(unittest.TestCase):
    def test_number_is_a_real_non_bool_number(self) -> None:
        for value in (0, -3, 2.5, float('inf'), float('nan')):
            self.assertTrue(desktop_helper.number(value), value)
        for value in (True, False, '1', None, [1], {}):
            self.assertFalse(desktop_helper.number(value), value)

    def test_warn_goes_to_stderr_with_the_helper_prefix(self) -> None:
        errors = io.StringIO()
        with contextlib.redirect_stderr(errors):
            desktop_helper.warn('trouble')
        self.assertEqual(errors.getvalue(), 'eyecursor-helper: trouble\n')


class DoctorTests(unittest.TestCase):
    def run_doctor(self, compositor: Any, modules: dict[str, Any] | None = None) -> tuple[int, Any]:
        output = io.StringIO()
        with (
            patch.object(desktop_helper, 'CDLL'),
            patch.object(desktop_helper, 'Hyprland', compositor),
            patch.dict(sys.modules, modules or {}),
            contextlib.redirect_stdout(output),
        ):
            code = desktop_helper.doctor()
        return code, json.loads(output.getvalue())

    def test_everything_available_exits_zero(self) -> None:
        compositor = MagicMock()
        compositor.return_value.query.return_value = [MONITOR]
        code, report = self.run_doctor(compositor, fake_gtk_modules())
        self.assertEqual(code, 0)
        self.assertEqual(report['compositor'], 'available')
        self.assertEqual(report['cairo'], '1.18.0')
        self.assertEqual(report['Gtk'], 'available')
        self.assertEqual(report['system_python'], sys.version.split()[0])

    def test_missing_gi_version_is_reported_per_library(self) -> None:
        modules = fake_gtk_modules()
        modules['gi'].require_version.side_effect = lambda name, version: (
            (_ for _ in ()).throw(ValueError(f'No {name}')) if name == 'Gtk4LayerShell' else None
        )
        compositor = MagicMock()
        compositor.return_value.query.return_value = [MONITOR]
        code, report = self.run_doctor(compositor, modules)
        self.assertEqual((code, report['Gtk4LayerShell']), (0, 'No Gtk4LayerShell'))
        self.assertEqual(report['Atspi'], 'available')

    def test_missing_native_libraries_and_no_compositor_exit_nonzero(self) -> None:
        output = io.StringIO()
        with (
            patch.object(desktop_helper, 'CDLL', side_effect=OSError('libgtk4-layer-shell')),
            patch.object(desktop_helper, 'Hyprland', side_effect=RuntimeError('No Hyprland')),
            contextlib.redirect_stdout(output),
        ):
            code = desktop_helper.doctor()
        report = json.loads(output.getvalue())
        self.assertEqual(code, 1)
        self.assertIn('libgtk4-layer-shell', report['native_libraries'])
        self.assertEqual(report['compositor'], 'unavailable: No Hyprland')

    def test_a_compositor_without_monitors_is_not_available(self) -> None:
        compositor = MagicMock()
        compositor.return_value.query.return_value = []
        code, report = self.run_doctor(compositor, fake_gtk_modules())
        self.assertEqual((code, report['compositor']), (1, 'no monitors'))

    def test_command_line_doctor_returns_its_status(self) -> None:
        with (
            patch.object(sys, 'argv', ['eyecursor-helper', '--doctor']),
            patch.object(desktop_helper, 'doctor', return_value=3),
        ):
            self.assertEqual(desktop_helper.main(), 3)


class HelperProcessTests(unittest.TestCase):
    """Runs ``main()`` end to end; each test is a scenario inside the fake GTK main loop."""

    def setUp(self) -> None:
        self.directory = Path(tempfile.mkdtemp(prefix='dh-'))
        self.addCleanup(shutil.rmtree, self.directory, True)
        self.bridge = Bridge(self.directory / 'control.sock')
        self.bridge.start()
        self.addCleanup(self.bridge.close)
        self.compositor = FakeCompositor()
        self.provider = FakeProvider()
        self.modules = fake_gtk_modules()
        self.gtk = self.modules['gi.repository'].Gtk
        self.layer = self.modules['gi.repository'].Gtk4LayerShell
        self.clock = [1000.0]
        self.seen: list[dict[str, Any]] = []
        self.tick: Any = None
        self.errors = io.StringIO()

    def now(self) -> float:
        return self.clock[0]

    # -- scenario helpers (run inside the fake Application.run) -------------------------

    def collect(self) -> None:
        while True:
            try:
                self.seen.append(self.bridge.incoming.get_nowait())
            except queue.Empty:
                return

    def pump(self, until: Any, timeout: float = 3.0, advance: float = 0.0) -> bool:
        """Tick the helper until ``until()`` holds; the helper's threads run for real."""
        deadline = time.monotonic() + timeout
        while time.monotonic() < deadline:
            self.clock[0] += advance
            self.tick()
            self.collect()
            if until():
                return True
            time.sleep(0.005)
        return False

    def shown(self) -> bool:
        """True once the overlay window was made visible (it is hidden at the first tick)."""
        calls = self.gtk.Window.return_value.set_visible.call_args_list
        return any(c.args == (True,) for c in calls)

    def messages(self, kind: str) -> list[dict[str, Any]]:
        return [m for m in self.seen if m.get('kind') == kind]

    def send(self, message: dict[str, Any]) -> None:
        self.assertTrue(self.bridge.send(message))

    def preview(self, **view: Any) -> dict[str, Any]:
        return {
            'kind': 'preview',
            'view': {'active': True, 'message': 'Release to activate', **view},
            'held': True,
            'enabled': True,
            'gaze': [10, 20],
            'high_contrast': True,
            'reduced_motion': False,
        }

    def run_helper(self, scenario: Any, *flags: str) -> int:
        application = self.gtk.Application.return_value

        def run(argv: list[str]) -> int:
            activate = next(c.args[1] for c in application.connect.call_args_list)
            activate(application)
            self.tick = self.modules['gi.repository'].GLib.timeout_add.call_args.args[1]
            self.assertTrue(self.pump(lambda: self.bridge.connected))
            self.clock[0] += 10  # Later than the cancellation the first tick records.
            scenario()
            return 0

        application.run.side_effect = run
        argv = ['eyecursor-helper', '--socket', str(self.bridge.path), *flags]
        with (
            patch.object(sys, 'argv', argv),
            patch.object(desktop_helper, 'CDLL'),
            patch.object(desktop_helper, 'Hyprland', return_value=self.compositor),
            patch.object(desktop_helper, 'AccessibleTargets', return_value=self.provider),
            patch.object(desktop_helper, 'time', SimpleNamespace(monotonic=self.now)),
            # The actuator's default clock is bound at definition time; give it the fake one.
            patch.object(
                desktop_helper,
                'NativeActuator',
                lambda provider, compositor: NativeActuator(provider, compositor, self.now),
            ),
            patch.object(desktop_helper.signal, 'signal'),
            patch.dict(sys.modules, self.modules),
            contextlib.redirect_stderr(self.errors),
        ):
            return desktop_helper.main()

    # -- scenarios ----------------------------------------------------------------------

    def test_context_and_targets_flow_to_the_controller(self) -> None:
        def scenario() -> None:
            self.assertTrue(self.pump(lambda: self.messages('targets'), advance=0.4))
            context = self.messages('context')[0]
            self.assertEqual(context['window'], '0xaa')
            geometry = context['geometry']
            self.assertEqual((geometry['width'], geometry['height']), (1920, 1080))
            self.assertEqual((geometry['x'], geometry['y'], geometry['scale']), (10, 20, 2.0))
            targets = self.messages('targets')[0]
            self.assertEqual(targets['window'], '0xaa')
            self.assertEqual(targets['targets'][0]['identity'], 't1')
            self.assertTrue(targets['available'])

        self.assertEqual(self.run_helper(scenario), 0)
        self.assertGreaterEqual(self.compositor.submap_resets, 1)

    def test_rotated_monitor_swaps_width_and_height(self) -> None:
        self.compositor.replies['monitors'] = [dict(MONITOR, transform=1)]

        def scenario() -> None:
            self.assertTrue(self.pump(lambda: self.messages('context')))
            geometry = self.messages('context')[0]['geometry']
            self.assertEqual((geometry['width'], geometry['height']), (1080, 1920))

        self.run_helper(scenario)

    def test_helper_own_window_or_other_monitor_is_never_scanned(self) -> None:
        self.compositor.replies['activewindow'] = dict(WINDOW, monitor=5)

        def scenario() -> None:
            self.assertTrue(self.pump(lambda: self.messages('targets'), advance=0.4))
            refusal = self.messages('targets')[0]
            self.assertEqual(refusal['targets'], [])
            self.assertFalse(refusal['available'])
            self.assertIn('Return to your browser', refusal['reason'])

        self.run_helper(scenario)

    def test_preview_shows_the_overlay_and_sets_an_accessible_description(self) -> None:
        window = self.gtk.Window.return_value

        def scenario() -> None:
            self.send(self.preview(selected={'label': 'Go'}, preview_only=True))
            self.assertTrue(self.pump(self.shown))
            self.assertEqual(window.set_visible.call_args.args, (True,))
            value = self.modules['gi.repository'].GObject.Value.return_value
            value.set_string.assert_called_with(
                'Eyecursor · Preview only · Release to activate: Go'
            )
            self.send(
                {'kind': 'preview', 'view': {'active': False, 'notice': False}, 'held': False}
            )
            self.assertTrue(self.pump(lambda: window.set_visible.call_args.args == (False,)))

        self.run_helper(scenario)

    def test_a_preview_without_a_view_object_is_ignored_with_a_warning(self) -> None:
        def scenario() -> None:
            self.send({'kind': 'preview', 'view': 'not a dict'})
            self.assertTrue(self.pump(lambda: 'without a view object' in self.errors.getvalue()))

        self.run_helper(scenario)

    def test_malformed_packets_are_skipped_but_a_protocol_mismatch_ends_the_helper(self) -> None:
        def scenario() -> None:
            self.bridge.outgoing.append(('x', b'not json\n'))
            self.bridge.outgoing.append(('x', b'[1, 2]\n'))
            self.assertTrue(self.pump(lambda: 'not an object' in self.errors.getvalue()))
            self.assertIn('malformed packet', self.errors.getvalue())
            self.bridge.outgoing.append(('x', b'{"version": 99, "kind": "preview"}\n'))
            application = self.gtk.Application.return_value
            self.assertTrue(self.pump(lambda: application.quit.called))

        self.assertEqual(self.run_helper(scenario), 0)

    def test_confirmed_action_runs_once_and_reports_its_result(self) -> None:
        def scenario() -> None:
            self.send(self.preview())
            self.assertTrue(self.pump(self.shown))
            self.send(
                {
                    'kind': 'execute',
                    'session': 1,
                    'timestamp': self.clock[0],
                    'target': {
                        'identity': 't1',
                        'window': '0xaa',
                        'revision': 'rev',
                        'bounds': {'x': 10, 'y': 10, 'width': 40, 'height': 20},
                        'label': 'Go',
                    },
                }
            )
            self.assertTrue(self.pump(lambda: self.messages('result')))
            result = self.messages('result')[0]
            self.assertIs(result['success'], True)
            self.assertEqual(len(self.provider.activated), 1)

        self.run_helper(scenario)

    def test_malformed_execute_reports_failure_instead_of_killing_the_worker(self) -> None:
        def scenario() -> None:
            self.send({'kind': 'execute', 'session': 3, 'timestamp': self.clock[0], 'target': {}})
            self.assertTrue(self.pump(lambda: self.messages('result')))
            self.assertIs(self.messages('result')[0]['success'], False)

        self.run_helper(scenario)

    def test_scroll_needs_an_enabled_held_gesture_and_a_matching_window(self) -> None:
        def scenario() -> None:
            self.send(self.preview())
            self.assertTrue(self.pump(self.shown))
            self.send(
                {'kind': 'scroll', 'direction': 1, 'timestamp': self.clock[0], 'window': '0xaa'}
            )
            self.assertTrue(self.pump(lambda: self.messages('scroll_result')))
            self.assertIs(self.messages('scroll_result')[0]['success'], True)
            self.assertEqual(self.compositor.scrolls[0][0], 1)
            # A focused text field blocks page keys.
            self.provider.editable = True
            self.send(
                {'kind': 'scroll', 'direction': -1, 'timestamp': self.clock[0], 'window': '0xaa'}
            )
            self.assertTrue(self.pump(lambda: len(self.messages('scroll_result')) == 2))
            self.assertIs(self.messages('scroll_result')[1]['success'], False)
            self.assertEqual(len(self.compositor.scrolls), 1)

        self.run_helper(scenario)

    def test_baseline_move_moves_the_pointer_only_when_fresh_and_enabled(self) -> None:
        def scenario() -> None:
            self.send(self.preview())
            self.assertTrue(self.pump(self.shown))
            self.send({'kind': 'baseline_move', 'x': 300, 'y': 200, 'timestamp': self.clock[0]})
            self.assertTrue(self.pump(lambda: self.compositor.moves))
            self.assertEqual(self.compositor.moves, [(300, 200)])
            self.send({'kind': 'baseline_move', 'x': 1, 'y': 1, 'timestamp': self.clock[0] - 5})
            self.send({'kind': 'baseline_move', 'x': 'a', 'y': 1, 'timestamp': self.clock[0]})
            self.pump(lambda: False, timeout=0.15)
            self.assertEqual(self.compositor.moves, [(300, 200)])

        self.run_helper(scenario)

    def test_monitor_and_reset_messages(self) -> None:
        def scenario() -> None:
            self.send({'kind': 'monitor', 'name': 'DP-1'})
            self.assertTrue(self.pump(lambda: self.layer.set_monitor.called))
            before = self.compositor.submap_resets
            self.send({'kind': 'reset', 'cancel': True})
            self.assertTrue(self.pump(lambda: self.compositor.submap_resets > before))

        self.run_helper(scenario)

    def test_physical_pointer_movement_cancels_the_held_gesture(self) -> None:
        def scenario() -> None:
            self.send(self.preview())
            self.assertTrue(self.pump(self.shown))
            self.pump(lambda: False, timeout=0.05)
            self.compositor.replies['cursorpos'] = {'x': 500, 'y': 500}
            self.assertTrue(self.pump(lambda: self.messages('command')))
            self.assertEqual(self.messages('command')[0]['reason'], 'Physical pointer moved')

        self.run_helper(scenario)

    def test_silent_controller_cancels_a_held_gesture(self) -> None:
        def scenario() -> None:
            self.send(self.preview())
            self.assertTrue(self.pump(self.shown))
            self.clock[0] += 1.0
            self.assertTrue(self.pump(lambda: self.messages('command')))
            self.assertEqual(self.messages('command')[-1]['reason'], 'Controller unavailable')

        self.run_helper(scenario)

    def test_compositor_errors_become_an_unavailable_message_not_a_crash(self) -> None:
        def scenario() -> None:
            self.compositor.replies['monitors'] = []
            self.assertTrue(self.pump(lambda: self.messages('unavailable')))
            self.assertIn('ValueError', self.messages('unavailable')[0]['reason'])
            self.compositor.replies['monitors'] = OSError('gone')
            self.assertTrue(
                self.pump(lambda: 'OSError' in str(self.messages('unavailable')[-1]['reason']))
            )

        self.run_helper(scenario)

    def test_other_applications_cannot_sneak_in_unknown_kinds(self) -> None:
        def scenario() -> None:
            self.send({'kind': 'format-disk'})
            self.send(self.preview())
            self.assertTrue(self.pump(self.shown))
            self.assertEqual(self.compositor.moves, [])

        self.run_helper(scenario)

    def test_missing_display_or_layer_shell_exits_before_connecting(self) -> None:
        for broken in ('init_check', 'is_supported'):
            with self.subTest(broken=broken):
                modules = fake_gtk_modules()
                if broken == 'init_check':
                    modules['gi.repository'].Gtk.init_check.return_value = False
                else:
                    modules['gi.repository'].Gtk4LayerShell.is_supported.return_value = False
                output = io.StringIO()
                with (
                    patch.object(sys, 'argv', ['eyecursor-helper', '--socket', '/nonexistent']),
                    patch.object(desktop_helper, 'CDLL'),
                    patch.dict(sys.modules, modules),
                    contextlib.redirect_stdout(output),
                ):
                    self.assertEqual(desktop_helper.main(), 1)
                self.assertIn('unavailable', output.getvalue())


# -- AT-SPI provider -------------------------------------------------------------------------


class ProviderConstructionTests(unittest.TestCase):
    def test_default_api_comes_from_pygobject_and_includes_its_error_type(self) -> None:
        modules = fake_gtk_modules()
        repository = modules['gi.repository']

        class GLibError(Exception):
            pass

        repository.GLib.Error = GLibError
        with patch.dict(sys.modules, modules):
            provider = AccessibleTargets()
        self.assertIs(provider.api, repository.Atspi)
        self.assertIs(provider.node_errors[0], GLibError)
        repository.Atspi.set_timeout.assert_called_once_with(50, 150)
        modules['gi'].require_version.assert_called_with('Atspi', '2.0')


class ProviderBranchTests(TargetFixture, unittest.TestCase):
    """Edge cases of the AT-SPI walk and activation guard, with the shared fake accessibles."""

    def test_nodes_without_geometry_or_actions_are_not_targets(self) -> None:
        no_component = Node('Orphan')
        no_component.get_component_iface = lambda: None  # type: ignore[method-assign]
        offscreen = Node('Away', bounds=Rect(-500, -500, 10, 10))
        no_action = Node('Plain', action=False)
        odd_action = Node('Odd')
        odd_action.get_action_name = lambda index: 'expand'  # type: ignore[method-assign]
        for node in (no_component, offscreen, no_action, odd_action):
            self.assertIsNone(self.provider.candidate(node, self.window), node.name)

    def test_editable_fields_get_a_focus_action_and_keep_their_label_clean(self) -> None:
        entry = Node('  Search\n  box ', 'entry', action=False)
        password = Node('', 'password text', action=False)
        rich = Node('Notes', 'text', action=False)
        rich.states.add('editable')
        found = {
            n.name or 'password': self.provider.candidate(n, self.window)
            for n in (entry, password, rich)
        }
        self.assertEqual(found['  Search\n  box '].label, 'Search box')
        self.assertEqual(found['  Search\n  box '].action, 'focus')
        self.assertEqual(found['password'].label, 'Password field')
        self.assertEqual(found['Notes'].role, 'text')

    def test_long_labels_are_truncated(self) -> None:
        target = self.provider.candidate(Node('x' * 500), self.window)
        self.assertEqual(len(target.label), 100)

    def test_incomplete_windows_are_not_scanned(self) -> None:
        for missing in ('address', 'pid', 'size'):
            with self.subTest(missing=missing):
                window = {k: v for k, v in self.window.items() if k != missing}
                self.assertEqual(self.provider.discover(window), ([], False))

    def test_gaze_seeds_the_walk_at_the_control_under_the_eyes(self) -> None:
        targets, available = self.provider.discover(self.window, gaze=(1280 + 110, 20 + 110))
        self.assertTrue(available)
        self.assertEqual([t.label for t in targets], ['Link'])
        # A gaze over empty space (or the frame itself) is harmless.
        self.assertTrue(self.provider.discover(self.window, gaze=(1281, 21))[1])
        self.frame.get_accessible_at_point = lambda x, y, coord: None  # type: ignore[method-assign]
        self.assertTrue(self.provider.discover(self.window, gaze=(1300, 100))[1])

    def test_focus_state_is_tracked_while_walking(self) -> None:
        self.provider.discover(self.window)
        self.assertTrue(self.provider.focused_editable)  # No focused node seen: cannot rule it out
        self.link.states.add('focused')
        self.provider.discover(self.window)
        self.assertFalse(self.provider.focused_editable)
        self.link.states.add('editable')
        self.provider.discover(self.window)
        self.assertTrue(self.provider.focused_editable)

    def test_frame_matched_by_title_only_when_unambiguous(self) -> None:
        self.frame.states.discard('active')
        self.assertEqual(self.provider.discover(self.window)[1], True)
        twin = Node('Browser', 'frame', False, Rect(0, 0, 800, 600), [self.link])
        self.frame.parent = None
        provider = AccessibleTargets(
            type(self.provider.api)(
                **{
                    **vars(self.provider.api),
                    'get_desktop': lambda _: Node(
                        children=[Node(children=[self.frame, twin, None])]
                    ),
                }
            )
        )
        self.assertEqual(provider.discover(self.window), ([], False))
        self.assertIn('unavailable', provider.last_error)

    def test_an_exhausted_deadline_gives_up_quietly(self) -> None:
        ticks = iter([0.0] + [10.0] * 50)
        with patch('eyecursor.targets.time.monotonic', lambda: next(ticks, 10.0)):
            self.assertEqual(self.provider.discover(self.window), ([], False))

    def test_editable_focus_is_checked_against_live_state(self) -> None:
        self.assertTrue(self.provider.editable_focused())  # Unknown until a scan has run.
        self.link.states.add('focused')
        self.provider.discover(self.window)
        self.assertFalse(self.provider.editable_focused())
        self.link.states.add('editable')  # Focus moved into a field after the scan.
        self.assertTrue(self.provider.editable_focused())
        self.link.states.discard('editable')
        self.link.get_state_set = lambda: (_ for _ in ()).throw(TimeoutError('hung'))  # type: ignore[method-assign]
        self.assertTrue(self.provider.editable_focused())  # An unresponsive node is not "safe".

    def test_activation_guards(self) -> None:
        targets, _ = self.provider.discover(self.window)
        target = targets[0]
        other = dict(self.window, address='elsewhere')
        self.assertFalse(self.provider.activate(target, other))
        self.assertFalse(self.provider.activate(target, self.window, lambda: False))
        self.assertFalse(AccessibleTargets(self.provider.api).activate(target, self.window))
        self.provider.objects.clear()
        self.assertFalse(self.provider.activate(target, self.window))
        self.assertEqual(self.link.calls, 0)

    def test_focus_targets_grab_focus_and_report_the_result(self) -> None:
        entry = Node('Name', 'entry', action=False)
        entry.parent = self.frame
        self.frame.children = [entry]
        targets, _ = self.provider.discover(self.window)
        self.assertEqual(targets[0].action, 'focus')
        self.assertTrue(self.provider.activate(targets[0], self.window))
        self.assertEqual(entry.calls, 1)

    def test_text_inside_a_control_resolves_to_the_actionable_ancestor(self) -> None:
        text = Node('inner', 'text', action=False, bounds=Rect(105, 105, 10, 10))
        text.parent = self.link
        self.link.children = [text]
        targets, _ = self.provider.discover(self.window)
        self.assertTrue(self.provider.activate(targets[0], self.window))
        self.assertEqual(self.link.calls, 1)

    def test_a_hit_test_that_never_reaches_the_target_is_refused(self) -> None:
        targets, _ = self.provider.discover(self.window)
        self.frame.get_accessible_at_point = lambda x, y, coord: None  # type: ignore[method-assign]
        self.assertFalse(self.provider.activate(targets[0], self.window))
        self.assertEqual(self.link.calls, 0)

    def test_vanishing_nodes_during_activation_fail_closed(self) -> None:
        targets, _ = self.provider.discover(self.window)
        self.provider.objects[targets[0].identity] = Vanishing()
        self.assertFalse(self.provider.activate(targets[0], self.window))


class LazyVersionTests(unittest.TestCase):
    def test_version_is_resolved_lazily_and_falls_back_for_a_source_tree(self) -> None:
        from importlib.metadata import PackageNotFoundError

        import eyecursor

        with patch('importlib.metadata.version', side_effect=PackageNotFoundError):
            self.assertEqual(eyecursor.__version__, '0.0.0+unknown')
        with patch('importlib.metadata.version', return_value='9.9'):
            self.assertEqual(eyecursor.__version__, '9.9')
        with self.assertRaises(AttributeError):
            eyecursor.nonexistent  # noqa: B018


if __name__ == '__main__':
    unittest.main()
