"""Pure gaze selection; never reads devices or sends desktop input."""

import math
from dataclasses import asdict, dataclass, field


@dataclass(frozen=True)
class Rect:
    x: float
    y: float
    width: float
    height: float

    def distance(self, x, y):
        return math.hypot(
            max(self.x - x, 0, x - self.x - self.width),
            max(self.y - y, 0, y - self.y - self.height),
        )

    def usable(self):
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

    def fresh(self, now, maximum_age):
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
    def from_dict(cls, value):
        bounds = Rect(**value['bounds'])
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
    def __init__(
        self,
        acquisition_ms=180,
        hysteresis_ms=120,
        sample_age_ms=150,
        radius=80,
        blink_grace_ms=300,
    ):
        self.acquisition = acquisition_ms / 1000
        self.hysteresis = hysteresis_ms / 1000
        self.maximum_age = sample_age_ms / 1000
        self.blink_grace = blink_grace_ms / 1000
        self.radius = radius
        self.sample = GazeSample(0)
        self.targets = []
        self.window = ''
        self.targets_time = 0
        self.targets_available = False
        self.session = None
        self.paused = False
        self.counter = 0
        self.blink_since = None
        self.last_now = 0
        self.trigger_label = 'F8'

    def configure(self, acquisition_ms, hysteresis_ms, sample_age_ms, radius):
        self.cancel('Comfort settings changed')
        self.acquisition = acquisition_ms / 1000
        self.hysteresis = hysteresis_ms / 1000
        self.maximum_age = sample_age_ms / 1000
        self.radius = radius

    def context(self, window, targets, timestamp, available=True):
        if window != self.window:
            self.cancel('Window changed')
        self.window, self.targets_time, self.targets_available = window, timestamp, available
        self.targets = [t for t in targets if t.window == window and t.bounds.usable()]
        if self.session and self.session.selected and self._current(self.session.selected) is None:
            self.cancel('Target changed')

    def _current(self, target):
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

    def press(self, now):
        if self.paused or (self.session and self.session.held):
            return  # Repeat cannot revive cancellation or start a new gesture.
        self.counter += 1
        self.session = InteractionSession(self.counter, self.window)
        self.tick(now)

    def cancel(self, reason='Cancelled'):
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

    def pause(self, value=True):
        self.paused = value
        self.cancel('Paused' if value else 'Ready')

    def observe(self, sample, now):
        if sample.timestamp >= self.sample.timestamp:
            self.sample = sample
            self.tick(now)

    def tick(self, now):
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
            if session.ready and session.selected in candidates:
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

    def cycle(self, direction, now):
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

    def scroll(self, direction, now):
        self.tick(now)
        session = self.session
        if not session or session.cancelled or direction not in (-1, 1):
            return False
        if not self.sample.fresh(now, self.maximum_age):
            return False
        session.scrolling, session.ready, session.selected = True, False, None
        session.reason = 'Scrolling · release to stop'
        return True

    def release(self, now):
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

    def view(self):
        session = self.session
        active = bool(session and session.held and not session.cancelled)
        selected = session.selected if active else None
        notice = bool(
            session and session.held and session.cancelled and self.last_now < session.notice_until
        )
        return {
            'active': active,
            'notice': notice,
            'state': 'Paused'
            if self.paused
            else (
                'Scrolling' if active and session.scrolling else 'Selecting' if active else 'Ready'
            ),
            'message': session.reason
            if session and session.held
            else ('Paused' if self.paused else f'Hold {self.trigger_label} to select'),
            'ready': bool(active and session.ready),
            'selected': asdict(selected) if selected else None,
            'alternatives': [
                asdict(t)
                for t in (session.candidates if active else [])
                if not selected or t.identity != selected.identity
            ][:3],
        }


class ActionDispatcher:
    """One attempt per gesture, including failed or uncertain attempts."""

    def __init__(self, execute, enabled=False):
        self.execute, self.enabled, self.last_session = execute, enabled, 0

    def dispatch(self, intent):
        if intent is None or intent.session <= self.last_session:
            return False
        self.last_session = intent.session
        if not self.enabled:
            return False
        self.execute(intent)
        return True
