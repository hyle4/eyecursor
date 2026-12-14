# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Pure gaze selection; never reads devices or sends desktop input."""

import math
from collections.abc import Callable
from dataclasses import asdict, dataclass, field
from typing import Any, Self


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    width: float
    height: float

    def distance(self, x: float, y: float) -> float:
        """Distance from a point to the rectangle; zero inside it."""
        return math.hypot(
            max(self.x - x, 0, x - self.x - self.width),
            max(self.y - y, 0, y - self.y - self.height),
        )

    def usable(self) -> bool:
        """True for a finite rectangle with positive area."""
        return (
            all(math.isfinite(v) for v in asdict(self).values())
            and self.width > 0
            and self.height > 0
        )


@dataclass(frozen=True)
class GazeSample:
    timestamp: float
    x: float = 0
    y: float = 0
    valid: bool = False
    blink: bool = False
    uncertainty: float = 80

    def fresh(self, now: float, maximum_age: float) -> bool:
        """True for a valid, open-eyed, recent, finite sample."""
        return (
            self.valid
            and not self.blink
            and 0 <= now - self.timestamp <= maximum_age
            and all(math.isfinite(v) for v in (self.x, self.y, self.uncertainty))
        )


@dataclass(frozen=True)
class TargetCandidate:
    identity: str
    window: str
    revision: str
    bounds: Rect
    label: str
    role: str = 'control'
    action: str = 'activate'

    @classmethod
    def from_dict(cls, value: dict[str, Any]) -> Self:
        """Build a candidate from an untrusted mapping; raises on malformed bounds."""
        raw = value['bounds']
        if not isinstance(raw, dict) or set(raw) != {'x', 'y', 'width', 'height'}:
            raise ValueError('Invalid target bounds')
        try:
            numbers = {
                key: float(item)
                for key, item in raw.items()
                if isinstance(item, (int, float)) and not isinstance(item, bool)
            }
        except OverflowError:
            raise ValueError('Invalid target bounds') from None
        if len(numbers) != 4:
            raise ValueError('Invalid target bounds')
        bounds = Rect(**numbers)
        if not bounds.usable():
            raise ValueError('Invalid target bounds')
        return cls(
            str(value['identity']),
            str(value['window']),
            str(value['revision']),
            bounds,
            str(value.get('label', 'Control'))[:100],
            str(value.get('role', 'control')),
            str(value.get('action', 'activate')),
        )


@dataclass(frozen=True)
class ActionIntent:
    session: int
    target: TargetCandidate
    timestamp: float


@dataclass
class InteractionSession:
    number: int
    window: str
    held: bool = True
    selected: TargetCandidate | None = None
    pending: TargetCandidate | None = None
    pending_since: float = 0
    ready: bool = False
    manual_choice: bool = False
    scrolling: bool = False
    cancelled: bool = False
    notice_until: float = 0
    reason: str = 'Finding nearby controls'
    candidates: list[TargetCandidate] = field(default_factory=list)


class SonarEngine:
    """Turns gaze samples and target snapshots into one previewed, confirmable selection."""

    def __init__(
        self,
        acquisition_ms: float = 180,
        hysteresis_ms: float = 120,
        sample_age_ms: float = 150,
        radius: float = 80,
        blink_grace_ms: float = 300,
    ) -> None:
        self.acquisition = acquisition_ms / 1000
        self.hysteresis = hysteresis_ms / 1000
        self.maximum_age = sample_age_ms / 1000
        self.blink_grace = blink_grace_ms / 1000
        self.radius = radius
        self.sample = GazeSample(0)
        self.targets: list[TargetCandidate] = []
        self.window = ''
        self.targets_time = 0.0
        self.targets_available = False
        self.session: InteractionSession | None = None
        self.paused = False
        self.counter = 0
        self.blink_since: float | None = None
        self.last_now = 0.0
        self.trigger_label = 'F8'

    def configure(
        self, acquisition_ms: float, hysteresis_ms: float, sample_age_ms: float, radius: float
    ) -> None:
        """Apply new comfort settings; cancels any gesture in progress."""
        self.cancel('Comfort settings changed')
        self.acquisition = acquisition_ms / 1000
        self.hysteresis = hysteresis_ms / 1000
        self.maximum_age = sample_age_ms / 1000
        self.radius = radius

    def context(
        self,
        window: str,
        targets: list[TargetCandidate],
        timestamp: float,
        available: bool = True,
    ) -> None:
        """Install the latest target snapshot for the active window."""
        if window != self.window:
            self.cancel('Window changed')
        self.window, self.targets_time, self.targets_available = window, timestamp, available
        self.targets = [t for t in targets if t.window == window and t.bounds.usable()]
        if self.session and self.session.selected and self._current(self.session.selected) is None:
            self.cancel('Target changed')

    def _current(self, target: TargetCandidate) -> TargetCandidate | None:
        return next(
            (
                t
                for t in self.targets
                if t.identity == target.identity
                and t.revision == target.revision
                and t.window == target.window
            ),
            None,
        )

    def press(self, now: float) -> None:
        """Start a gesture (trigger pressed); key repeat is ignored."""
        if self.paused or (self.session and self.session.held):
            return  # Repeat cannot revive cancellation or start a new gesture.
        self.counter += 1
        self.session = InteractionSession(self.counter, self.window)
        self.tick(now)

    def cancel(self, reason: str = 'Cancelled') -> None:
        """Cancel the current gesture; it cannot revive until the trigger is pressed again."""
        if self.session:
            self.session.cancelled = True
            self.session.ready = False
            self.session.selected = self.session.pending = None
            self.session.reason = reason
            self.session.notice_until = (
                self.last_now + 0.8
                if reason
                in (
                    'Use mouse here',
                    'Tracking unavailable',
                    'Target changed',
                    'Use page keys here',
                )
                else 0
            )

    def pause(self, value: bool = True) -> None:
        """Pause or resume selection."""
        self.paused = value
        self.cancel('Paused' if value else 'Ready')

    def observe(self, sample: GazeSample, now: float) -> None:
        """Accept a gaze sample; samples older than the latest are ignored."""
        if sample.timestamp >= self.sample.timestamp:
            self.sample = sample
            self.tick(now)

    def tick(self, now: float) -> None:
        """Advance the gesture state machine to ``now``."""
        if now < self.last_now:
            self.cancel('Clock discontinuity')
        self.last_now = now
        session = self.session
        if not session or not session.held or session.cancelled:
            return
        if self.paused or session.window != self.window:
            self.cancel('Window changed or paused')
            return
        if not self.targets_available or not 0 <= now - self.targets_time <= 0.6:
            self.cancel('Use mouse here')
            return
        if self.sample.blink:
            if self.blink_since is None:
                self.blink_since = now
            session.ready = False
            session.pending = None
            session.reason = 'Waiting for eyes to reopen'
            if (
                now - self.blink_since > self.blink_grace
                or now - self.sample.timestamp > self.maximum_age
            ):
                self.cancel('Tracking unavailable')
            return
        if not self.sample.fresh(now, self.maximum_age):
            self.cancel('Tracking unavailable')
            return
        self.blink_since = None
        if session.scrolling:
            session.reason = 'Scrolling · release to stop'
            return
        radius = min(160, max(48, self.radius, self.sample.uncertainty))
        candidates = [
            t for t in self.targets if t.bounds.distance(self.sample.x, self.sample.y) <= radius
        ]
        candidates.sort(
            key=lambda t: (
                t.bounds.distance(self.sample.x, self.sample.y),
                t.bounds.width * t.bounds.height,
                t.identity,
            )
        )
        session.candidates = candidates
        if not candidates and not session.manual_choice:
            session.ready = False
            session.selected = session.pending = None
            session.reason = 'Use mouse here'
            return
        if session.manual_choice and session.selected:
            chosen = self._current(session.selected)
            if chosen is None:
                self.cancel('Target changed')
                return
        else:
            chosen = candidates[0]
            if session.ready and session.selected not in candidates:
                # The armed target left reach (or vanished): never keep it armed for release.
                session.ready = False
                session.selected = session.pending = None
                session.reason = 'Settling on target'
            elif session.ready and session.selected in candidates:
                previous = session.selected
                old_distance = previous.bounds.distance(self.sample.x, self.sample.y)
                new_distance = chosen.bounds.distance(self.sample.x, self.sample.y)
                if new_distance >= old_distance * 0.8:
                    chosen = previous
        if session.ready and session.selected == chosen:
            session.pending, session.pending_since = chosen, now
            session.reason = 'Release to activate'
            return
        if session.pending != chosen:
            session.pending, session.pending_since = chosen, now
        threshold = self.hysteresis if session.ready else self.acquisition
        if now - session.pending_since >= threshold:
            session.selected, session.ready = chosen, True
            session.reason = 'Release to activate'
        elif not session.ready:
            session.selected = chosen
            session.reason = 'Settling on target'

    def cycle(self, direction: int, now: float) -> None:
        """Manually step the selection among nearby candidates."""
        self.tick(now)
        session = self.session
        if not session or session.cancelled or session.scrolling or not session.candidates:
            return
        if not self.sample.fresh(now, self.maximum_age):
            return
        index = (
            session.candidates.index(session.selected)
            if session.selected in session.candidates
            else -1
        )
        session.selected = session.candidates[(index + direction) % len(session.candidates)]
        session.pending = session.selected
        session.manual_choice, session.ready = True, True
        session.reason = 'Release to activate'

    def scroll(self, direction: int, now: float) -> bool:
        """Switch the gesture to scrolling; True when accepted."""
        self.tick(now)
        session = self.session
        if not session or session.cancelled or direction not in (-1, 1):
            return False
        if not self.sample.fresh(now, self.maximum_age):
            return False
        session.scrolling, session.ready, session.selected = True, False, None
        session.reason = 'Scrolling · release to stop'
        return True

    def release(self, now: float) -> ActionIntent | None:
        """End the gesture; returns an intent only when a ready target is still valid."""
        self.tick(now)
        session = self.session
        if not session or not session.held:
            return None
        session.held = False
        if (
            session.cancelled
            or session.scrolling
            or not session.ready
            or not session.selected
            or not self.sample.fresh(now, self.maximum_age)
            or session.window != self.window
            or self._current(session.selected) is None
        ):
            return None
        intent = ActionIntent(session.number, session.selected, now)
        session.ready = False
        return intent

    def view(self) -> dict[str, Any]:
        """Snapshot of what the overlay should show."""
        session = self.session
        live = session if session and session.held and not session.cancelled else None
        active = live is not None
        selected = live.selected if live else None
        notice = bool(
            session and session.held and session.cancelled and self.last_now < session.notice_until
        )
        return {
            'active': active,
            'notice': notice,
            'state': 'Paused'
            if self.paused
            else ('Scrolling' if live and live.scrolling else 'Selecting' if live else 'Ready'),
            'message': session.reason
            if session and session.held
            else ('Paused' if self.paused else f'Hold {self.trigger_label} to select'),
            'ready': bool(live and live.ready),
            'selected': asdict(selected) if selected else None,
            'alternatives': [
                asdict(t)
                for t in (live.candidates if live else [])
                if not selected or t.identity != selected.identity
            ][:3],
        }


class ActionDispatcher:
    """One attempt per gesture, including failed or uncertain attempts."""

    def __init__(self, execute: Callable[[ActionIntent], object], enabled: bool = False) -> None:
        self.execute, self.enabled, self.last_session = execute, enabled, 0

    def dispatch(self, intent: ActionIntent | None) -> bool:
        """Run ``execute`` once per session; False when skipped."""
        if intent is None or intent.session <= self.last_session:
            return False
        self.last_session = intent.session
        if not self.enabled:
            return False
        self.execute(intent)
        return True
