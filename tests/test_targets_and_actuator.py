# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

import unittest
from dataclasses import asdict
from types import SimpleNamespace
from typing import Any

from eyecursor.actuator import NativeActuator
from eyecursor.sonar import Rect
from eyecursor.targets import AccessibleTargets, transform_bounds


class States:
    def __init__(self, values):
        self.values = set(values)

    def contains(self, value):
        return value in self.values


class Node:
    def __init__(
        self, name='Link', role='link', action=True, bounds=None, children=(), visible=True
    ):
        self.name, self.role, self.action = name, role, action
        self.bounds = bounds or Rect(100, 100, 50, 30)
        self.children = children
        self.states = {'showing', 'visible', 'enabled'} if visible else {'enabled'}
        self.path = f'/node/{id(self)}'
        self.calls = 0
        self.on_extents = None
        self.fail_action = False
        self.parent = None

    def get_process_id(self):
        return 42

    def get_state_set(self):
        return States(self.states)

    def get_role_name(self):
        return self.role

    def get_component_iface(self):
        return self

    def get_action_iface(self):
        return self if self.action else None

    def get_extents(self, coord):
        if self.on_extents:
            self.on_extents()
        return self.bounds

    def get_n_actions(self):
        return 1

    def get_action_name(self, index):
        return 'click'

    def get_name(self):
        return self.name

    def get_child_count(self):
        return len(self.children)

    def get_child_at_index(self, index):
        return self.children[index]

    def get_parent(self):
        return self.parent

    def get_accessible_at_point(self, x, y, coord):
        for child in self.children:
            if child.bounds.distance(x, y) == 0:
                return child
        return self

    def grab_focus(self):
        self.calls += 1
        return True

    def do_action(self, index):
        self.calls += 1
        if self.fail_action:
            raise TimeoutError('Unknown result')
        return True


def fake_api(frame):
    states = SimpleNamespace(
        **{
            k.upper(): k
            for k in ['showing', 'visible', 'enabled', 'sensitive', 'active', 'focused', 'editable']
        }
    )
    return SimpleNamespace(
        StateType=states,
        CoordType=SimpleNamespace(WINDOW='window'),
        set_timeout=lambda *_: None,
        get_desktop=lambda _: Node(children=[Node(children=[frame])]),
    )


class Compositor:
    def __init__(self, window):
        self.window = window
        self.cursor = {'x': 30, 'y': 40}

    def query(self, name):
        return self.window if name == 'activewindow' else self.cursor


class Vanishing(Node):
    """An accessible that disappears mid-walk (a D-Bus call fails)."""

    def __init__(self, error: Exception | None = None, **kwargs: Any) -> None:
        super().__init__('Gone', **kwargs)
        self.error = error or TimeoutError('gone')

    def get_state_set(self):
        raise self.error


class TargetFixture:
    def setUp(self) -> None:
        self.window = {
            'address': 'browser',
            'pid': 42,
            'at': [1280, 20],
            'size': [800, 600],
            'title': 'Browser',
            'class': 'chromium',
        }
        self.link = Node()
        self.frame = Node('Browser', 'frame', False, Rect(0, 0, 800, 600), [self.link])
        self.frame.states.add('active')
        self.link.parent = self.frame
        self.provider = AccessibleTargets(fake_api(self.frame))


class TargetTests(TargetFixture, unittest.TestCase):
    def test_vanishing_node_is_skipped_and_counted_without_hiding_others(self) -> None:
        self.frame.children = [Vanishing(), self.link]
        targets, available = self.provider.discover(self.window)
        self.assertTrue(available)
        self.assertEqual([t.identity for t in targets], [self.provider._identity(self.link)])
        self.assertEqual(self.provider.skipped_nodes, 1)

    def test_unexpected_error_fails_closed_instead_of_being_swallowed(self) -> None:
        self.frame.children = [Vanishing(KeyError('bug')), self.link]
        targets, available = self.provider.discover(self.window)
        self.assertEqual((targets, available), ([], False))
        self.assertIn('KeyError', self.provider.last_error)

    def test_window_coordinates_are_not_scaled_twice(self) -> None:
        bounds = transform_bounds(Rect(100, 100, 50, 30), dict(self.window, scale=1.25))
        self.assertEqual(bounds, Rect(1380, 120, 50, 30))

    def test_offscreen_rectangles_rejected_and_partial_rectangles_clipped(self) -> None:
        self.assertIsNone(transform_bounds(Rect(-100, 100, 20, 20), self.window))
        self.assertEqual(
            transform_bounds(Rect(-10, 100, 50, 20), self.window), Rect(1280, 120, 40, 20)
        )

    def test_discovery_excludes_hidden_and_readonly_text(self) -> None:
        hidden = Node(visible=False)
        plain_text = Node('Reading text', 'text', False)
        self.frame.children = [self.link, hidden, plain_text]
        targets, available = self.provider.discover(self.window)
        self.assertTrue(available)
        self.assertEqual(len(targets), 1)
        self.assertEqual(targets[0].label, 'Link')

    def test_unrecognized_frame_fails_closed(self) -> None:
        targets, available = self.provider.discover(dict(self.window, pid=100))
        self.assertFalse(available)
        self.assertEqual(targets, [])

    def test_changed_bounds_cannot_activate_old_target(self) -> None:
        targets, _ = self.provider.discover(self.window)
        self.link.bounds = Rect(101, 100, 50, 30)
        self.assertFalse(self.provider.activate(targets[0], self.window))
        self.assertEqual(self.link.calls, 0)

    def test_plain_text_does_not_become_clickable_by_contrast(self) -> None:
        self.assertIsNone(self.provider.candidate(Node('Text', 'text', False), self.window))


class ActuatorTests(TargetFixture, unittest.TestCase):
    def setUp(self) -> None:
        super().setUp()
        targets, _ = self.provider.discover(self.window)
        self.now = 10.0
        self.message = {'session': 1, 'timestamp': 10, 'target': asdict(targets[0])}
        self.compositor = Compositor(self.window)
        self.actuator = NativeActuator(self.provider, self.compositor, lambda: self.now)

    def execute(self, enabled=True, cancelled=0, cursor=None):
        return self.actuator.execute(self.message, lambda: enabled, lambda: cancelled, cursor)

    def test_valid_action_is_one_attempt(self) -> None:
        self.assertTrue(self.execute())
        self.assertFalse(self.execute())
        self.assertEqual(self.link.calls, 1)

    def test_disabled_action_consumes_gesture(self) -> None:
        self.assertFalse(self.execute(False))
        self.assertFalse(self.execute(True))
        self.assertEqual(self.link.calls, 0)

    def test_expired_action_rejected(self) -> None:
        self.now = 10.151
        self.assertFalse(self.execute())

    def test_cancel_wins_over_queued_action(self) -> None:
        self.assertFalse(self.execute(cancelled=10.01))

    def test_pointer_handoff_wins_over_queued_action(self) -> None:
        self.assertFalse(self.execute(cursor={'x': 31, 'y': 40}))

    def test_context_rechecked_immediately_before_dispatch(self) -> None:
        self.link.on_extents = lambda: setattr(
            self.compositor, 'window', dict(self.window, address='other')
        )
        self.assertFalse(self.execute())
        self.assertEqual(self.link.calls, 0)

    def test_timeout_cannot_retry_or_fall_back(self) -> None:
        self.link.fail_action = True
        self.assertFalse(self.execute())
        self.assertFalse(self.execute())
        self.assertEqual(self.link.calls, 1)

    def test_target_change_while_queued_rejected(self) -> None:
        self.link.bounds = Rect(101, 100, 50, 30)
        self.assertFalse(self.execute())
        self.assertEqual(self.link.calls, 0)

    def test_covered_target_is_not_activated(self) -> None:
        dialog = Node('Dialog', 'dialog', False, Rect(80, 80, 200, 200))
        dialog.parent = self.frame
        self.frame.children = [dialog, self.link]
        self.assertFalse(self.execute())
        self.assertEqual(self.link.calls, 0)


if __name__ == '__main__':
    unittest.main()
