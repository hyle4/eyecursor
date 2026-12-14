# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""AT-SPI targeting for the active Hyprland window, in logical desktop coordinates."""

import hashlib
import json
import logging
import time
from collections import deque
from collections.abc import Callable
from dataclasses import asdict
from typing import Any

from eyecursor.sonar import Rect, TargetCandidate

log = logging.getLogger(__name__)

ACTION_NAMES = {'click', 'press', 'activate', 'jump', 'select', 'open'}
FIELD_ROLES = {'entry', 'password text', 'text entry'}
ACTION_ROLES = {
    'pushbutton',
    'push button',
    'button',
    'toggle button',
    'link',
    'page tab',
    'check box',
    'radio button',
    'menu item',
    'check menu item',
    'radio menu item',
    'combo box',
    'list item',
    'table cell',
}


def transform_bounds(bounds: Rect, window: dict[str, Any]) -> Rect | None:
    """Window-relative bounds to desktop coordinates, clipped to the window; None if invisible."""
    # AT-SPI WINDOW coordinates and Hyprland client coordinates are logical units.
    # Do not multiply them by output scale; only raster rendering uses device pixels.
    rect = Rect(window['at'][0] + bounds.x, window['at'][1] + bounds.y, bounds.width, bounds.height)
    visible = Rect(*window['at'], *window['size'])
    x, y = max(rect.x, visible.x), max(rect.y, visible.y)
    right = min(rect.x + rect.width, visible.x + visible.width)
    bottom = min(rect.y + rect.height, visible.y + visible.height)
    clipped = Rect(x, y, right - x, bottom - y)
    return clipped if clipped.usable() else None


# A node that disappears or stops answering mid-walk raises one of these (GLib.Error is added
# when PyGObject is in use); anything else is a bug and must not be swallowed per node.
NODE_ERRORS: tuple[type[Exception], ...] = (
    OSError,
    RuntimeError,
    AttributeError,
    TypeError,
    ValueError,
)


class AccessibleTargets:
    """Discovers and activates AT-SPI controls of the active window."""

    def __init__(self, atspi: Any = None) -> None:
        self.node_errors = NODE_ERRORS
        if atspi is None:
            import gi

            gi.require_version('Atspi', '2.0')
            from gi.repository import Atspi, GLib

            atspi = Atspi
            self.node_errors = (GLib.Error, *NODE_ERRORS)
        self.api = atspi
        self.skipped_nodes = 0
        self.api.set_timeout(50, 150)
        self.objects: dict[str, Any] = {}
        self.window: dict[str, Any] | None = None
        self.last_error = ''
        self.focused_editable = True

    def _visible(self, node: Any) -> bool:
        state = node.get_state_set()
        return bool(
            state.contains(self.api.StateType.SHOWING)
            and state.contains(self.api.StateType.VISIBLE)
            and (
                state.contains(self.api.StateType.ENABLED)
                or state.contains(self.api.StateType.SENSITIVE)
            )
        )

    def _identity(self, node: Any) -> str:
        # D-Bus object references are stable across tree refreshes; fallback is session-local.
        return f'{node.get_process_id()}:{getattr(node, "path", str(hash(node)))}'

    def candidate(self, node: Any, window: dict[str, Any]) -> TargetCandidate | None:
        """The actionable target for ``node``, or None."""
        if not self._visible(node):
            return None
        role = node.get_role_name().lower()
        editable = role in FIELD_ROLES or (
            role == 'text' and node.get_state_set().contains(self.api.StateType.EDITABLE)
        )
        if role not in ACTION_ROLES and not editable:
            return None
        component = node.get_component_iface()
        if component is None:
            return None
        bounds = component.get_extents(self.api.CoordType.WINDOW)
        rect = transform_bounds(bounds, window)
        if rect is None:
            return None
        action = node.get_action_iface()
        name = None
        if action:
            for index in range(min(action.get_n_actions(), 12)):
                if action.get_action_name(index).lower() in ACTION_NAMES:
                    name = f'action:{index}'
                    break
        if name is None and editable:
            name = 'focus'
        if name is None:
            return None
        label = ' '.join(
            (
                node.get_name() or ('Password field' if role == 'password text' else role.title())
            ).split()
        )
        identity = self._identity(node)
        revision = hashlib.sha256(
            json.dumps([asdict(rect), role, name, label], sort_keys=True).encode()
        ).hexdigest()[:16]
        return TargetCandidate(identity, window['address'], revision, rect, label[:100], role, name)

    def _frame(self, window: dict[str, Any], deadline: float) -> Any:
        desktop = self.api.get_desktop(0)
        matches = []
        for index in range(desktop.get_child_count()):
            if time.monotonic() >= deadline:
                return None
            app = desktop.get_child_at_index(index)
            if app is None or app.get_process_id() != window.get('pid'):
                continue
            for child_index in range(min(app.get_child_count(), 64)):
                if time.monotonic() >= deadline:
                    return None
                frame = app.get_child_at_index(child_index)
                if frame is None:
                    continue
                state = frame.get_state_set()
                if state.contains(self.api.StateType.ACTIVE):
                    return frame
                if frame.get_name() == window.get('title'):
                    matches.append(frame)
        return matches[0] if len(matches) == 1 else None

    def discover(
        self, window: dict[str, Any], gaze: Any = None
    ) -> tuple[list[TargetCandidate], bool]:
        """Walk the window's accessibility tree; returns (targets, available)."""
        self.window = window
        self.objects = {}
        self.last_error = ''
        self.focused_editable = True
        if not window.get('address') or not window.get('pid') or not window.get('size'):
            return [], False
        deadline = time.monotonic() + 0.12
        try:
            frame = self._frame(window, deadline)
            if frame is None:
                self.last_error = 'Accessibility unavailable for this window'
                return [], False
            pending = deque([frame])
            # Start near the gaze region so large browser trees do not bury visible links.
            if gaze:
                component = frame.get_component_iface()
                if component:
                    hit = component.get_accessible_at_point(
                        int(gaze[0] - window['at'][0]),
                        int(gaze[1] - window['at'][1]),
                        self.api.CoordType.WINDOW,
                    )
                    for _ in range(5):
                        if hit is None or hit == frame:
                            break
                        pending.appendleft(hit)
                        hit = hit.get_parent()
            seen: set[str] = set()
            candidates: list[TargetCandidate] = []
            while pending and len(seen) < 500 and time.monotonic() < deadline:
                node = pending.popleft()
                if node is None:
                    continue
                identity = self._identity(node)
                if identity in seen:
                    continue
                seen.add(identity)
                try:
                    if not self._visible(node):
                        continue
                    state = node.get_state_set()
                    if state.contains(self.api.StateType.FOCUSED):
                        self.focused_editable = state.contains(self.api.StateType.EDITABLE)
                    target = self.candidate(node, window)
                    if target:
                        candidates.append(target)
                        self.objects[target.identity] = node
                    for index in range(min(node.get_child_count(), 256)):
                        if time.monotonic() >= deadline:
                            break
                        pending.append(node.get_child_at_index(index))
                except self.node_errors as exc:
                    # A disappearing or unresponsive accessible invalidates only that node.
                    self.skipped_nodes += 1
                    log.debug('Skipped accessible node: %s', type(exc).__name__)
            return candidates[:256], True
        except Exception as exc:
            self.last_error = f'Accessibility unavailable: {type(exc).__name__}'
            return [], False

    def activate(
        self,
        target: TargetCandidate,
        current_window: dict[str, Any],
        permitted: Callable[[], bool] = lambda: True,
    ) -> bool:
        """Perform the target's action once, if everything still matches."""
        if not self.window or current_window.get('address') != target.window:
            return False
        node = self.objects.get(target.identity)
        if node is None:
            return False
        try:
            fresh = self.candidate(node, current_window)
            if fresh != target or not self._hit_target(target, current_window) or not permitted():
                return False
            if target.action == 'focus':
                return bool(node.get_component_iface().grab_focus())
            return bool(node.get_action_iface().do_action(int(target.action.split(':')[1])))
        except Exception:
            return False  # Never fall back to another action after an uncertain attempt.

    def _hit_target(self, target: TargetCandidate, window: dict[str, Any]) -> bool:
        """Reject a covered control by checking the browser's current accessible hit test."""
        deadline = time.monotonic() + 0.05
        current = self._frame(window, deadline)
        if current is None:
            return False
        x = int(target.bounds.x + target.bounds.width / 2 - window['at'][0])
        y = int(target.bounds.y + target.bounds.height / 2 - window['at'][1])
        seen = set()
        for _ in range(12):
            if current is None or time.monotonic() >= deadline:
                return False
            identity = self._identity(current)
            if identity == target.identity:
                return True
            if identity in seen:
                break
            seen.add(identity)
            component = current.get_component_iface()
            if component is None:
                break
            hit = component.get_accessible_at_point(x, y, self.api.CoordType.WINDOW)
            if hit is None or hit == current:
                break
            current = hit
        # Text within a link may be the deepest hit; its actionable ancestor is the target.
        for _ in range(12):
            if current is None or time.monotonic() >= deadline:
                return False
            if self._identity(current) == target.identity:
                return True
            current = current.get_parent()
        return False

    def editable_focused(self) -> bool:
        """True when a text field has focus, or when that cannot be ruled out."""
        if self.focused_editable:
            return True
        for node in self.objects.values():
            try:
                state = node.get_state_set()
                if state.contains(self.api.StateType.FOCUSED) and state.contains(
                    self.api.StateType.EDITABLE
                ):
                    return True
            except Exception:
                return True
        return False
