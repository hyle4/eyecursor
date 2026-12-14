# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Property tests for the gaze-selection state machine; the oracle is tracked independently."""

import math

import pytest

pytest.importorskip('hypothesis')
from hypothesis import example, given, settings
from hypothesis import strategies as st

from eyecursor.sonar import (
    ActionDispatcher,
    ActionIntent,
    GazeSample,
    Rect,
    SonarEngine,
    TargetCandidate,
)

AGE = 0.15  # SonarEngine default sample_age_ms / 1000
REACH_CAP = 160  # The engine never looks further than this, whatever the uncertainty.
WINDOWS = ('w1', 'w2')
IDENTITIES = ('a', 'b', 'c')


def target(identity: str, window: str, revision: str, x: float, y: float) -> TargetCandidate:
    return TargetCandidate(identity, window, revision, Rect(x, y, 40, 20), identity)


# Narrow ranges and skewed choices keep most programs close to a real gesture, so activations
# (and the near misses around them) are common; test_the_search_reaches_activations proves it.
coordinate = st.floats(0, 160, allow_nan=False, allow_infinity=False)
steps = st.sampled_from([0.0, 0.01, 0.05, 0.1, 0.1, 0.2, 0.2, 0.5, 1.0])
common_window = st.sampled_from(['w1'] * 24 + ['w2'])


def weighted(weight: int, *choices: st.SearchStrategy) -> st.SearchStrategy:
    return st.one_of(*([st.tuples(*choices)] * weight))


operation = st.one_of(
    weighted(4, st.just('press')),
    weighted(5, st.just('release')),
    weighted(6, st.just('tick')),
    weighted(1, st.just('cancel')),
    weighted(1, st.just('pause'), st.sampled_from([True, False, False, False])),
    weighted(2, st.just('cycle'), st.sampled_from([-1, 1])),
    weighted(1, st.just('scroll'), st.sampled_from([-1, 0, 1])),
    weighted(
        12,
        st.just('sample'),
        coordinate,
        coordinate,
        st.sampled_from([True] * 19 + [False]),  # valid
        st.sampled_from([False] * 15 + [True]),  # blink
        st.sampled_from([20.0, 20.0, 80.0, 400.0]),  # uncertainty
        st.sampled_from([0.0] * 14 + [0.1, 0.4]),  # age of the sample when it arrives
    ),
    weighted(
        8,
        st.just('context'),
        common_window,
        st.lists(
            st.tuples(
                st.sampled_from(IDENTITIES),
                common_window,
                st.sampled_from(['r1'] * 10 + ['r2']),
                coordinate,
                coordinate,
            ),
            min_size=1,
            max_size=3,
        ),
        st.sampled_from([True] * 19 + [False]),  # available
        st.sampled_from([0.0] * 14 + [0.3, 0.9]),  # age of the snapshot
    ),
)
refresh = st.sampled_from([True] * 9 + [False])  # live helper and tracker: a fresh scan and gaze
random_programs = st.lists(st.tuples(steps, refresh, operation), max_size=60)

entries = st.lists(
    st.tuples(
        st.sampled_from(IDENTITIES),
        st.just('w1'),
        st.sampled_from(['r1', 'r1', 'r2']),
        coordinate,
        coordinate,
    ),
    min_size=1,
    max_size=3,
)
good_sample = st.tuples(
    st.just('sample'),
    coordinate,
    coordinate,
    st.just(True),
    st.just(False),
    st.just(20.0),
    st.just(0.0),
)
holding = st.lists(
    st.tuples(
        st.sampled_from([0.05, 0.1, 0.1, 0.2]),
        st.just(True),
        st.one_of(good_sample, st.tuples(st.just('tick'))),
    ),
    min_size=3,
    max_size=6,
)
disturbance = st.lists(st.tuples(steps, refresh, operation), max_size=3)


@st.composite
def gestures(draw):
    """A plausible hold-and-release, with a few arbitrary operations mixed in."""
    world = draw(entries)
    return [
        (0.0, True, ('context', 'w1', world, True, 0.0)),
        (0.0, True, draw(good_sample)),
        (0.0, True, ('press',)),
        *draw(holding),
        *draw(disturbance),
        (draw(st.sampled_from([0.0, 0.05, 0.2, 0.7])), draw(st.booleans()), ('release',)),
    ]


programs = st.one_of(
    random_programs,
    st.lists(gestures(), min_size=1, max_size=4).map(lambda parts: [x for p in parts for x in p]),
)


class Harness:
    """Drives an engine while tracking what a correct release is allowed to do."""

    def __init__(self) -> None:
        self.engine = SonarEngine()
        self.now = 1000.0
        self.sample = GazeSample(0)
        self.window = ''
        self.targets: list[TargetCandidate] = []
        self.available = False
        self.targets_time = 0.0
        self.paused = False
        self.world: tuple[str, list[tuple], bool] | None = None
        self.intents: list[ActionIntent] = []
        self.scrolled: set[int] = set()

    def fresh(self) -> bool:
        s = self.sample
        return (
            s.valid
            and not s.blink
            and 0 <= self.now - s.timestamp <= AGE
            and all(math.isfinite(v) for v in (s.x, s.y, s.uncertainty))
        )

    def apply(self, name: str, *args: object) -> None:
        engine = self.engine
        if name == 'press':
            held_before = bool(engine.session and engine.session.held)
            previous = engine.session
            engine.press(self.now)
            if held_before:
                assert engine.session is previous  # Key repeat never starts or revives a gesture
        elif name == 'release':
            self.release()
        elif name == 'tick':
            engine.tick(self.now)
        elif name == 'cancel':
            engine.cancel()
            view = engine.view()
            assert not view['active']
            assert not view['ready']
            assert view['selected'] is None
            assert engine.release(self.now) is None  # A cancelled gesture cannot activate
        elif name == 'pause':
            self.paused = bool(args[0])
            engine.pause(self.paused)
            assert not engine.view()['active']
        elif name == 'cycle':
            engine.cycle(int(args[0]), self.now)  # type: ignore[call-overload]
        elif name == 'scroll':
            session = engine.session
            if engine.scroll(int(args[0]), self.now) and session:  # type: ignore[call-overload]
                self.scrolled.add(session.number)
        elif name == 'sample':
            x, y, valid, blink, uncertainty, age = args
            sample = GazeSample(self.now - age, x, y, valid, blink, uncertainty)  # type: ignore[arg-type]
            if sample.timestamp >= self.sample.timestamp:
                self.sample = sample
            engine.observe(sample, self.now)
        elif name == 'context':
            window, entries, available, age = args
            self.world = (window, entries, bool(available))  # type: ignore[assignment]
            self.window, self.available = window, bool(available)  # type: ignore[assignment]
            self.targets_time = self.now - age  # type: ignore[operator]
            candidates = [target(*entry) for entry in entries]  # type: ignore[attr-defined]
            self.targets = [t for t in candidates if t.window == window]
            engine.context(window, candidates, self.targets_time, bool(available))  # type: ignore[arg-type]

    def rescan(self) -> None:
        """Re-send the last snapshot as a fresh scan, as the desktop helper does every tick."""
        if self.world is not None:
            window, entries, available = self.world
            self.apply('context', window, entries, available, 0.0)

    def retrack(self) -> None:
        """The tracker streams the last gaze again at the current time."""
        last = self.sample
        if last.timestamp:
            self.apply('sample', last.x, last.y, last.valid, last.blink, last.uncertainty, 0.0)

    def release(self) -> None:
        engine = self.engine
        session = engine.session
        held = bool(session and session.held)
        intent = engine.release(self.now)
        if intent is None:
            assert not engine.view()['active']
            return
        assert held
        assert session is not None
        assert intent.session == session.number
        assert intent.session not in {i.session for i in self.intents}, 'two intents per hold'
        assert intent.session not in self.scrolled, 'release after scroll must not activate'
        assert not self.paused
        assert self.fresh(), 'activation needs a fresh, open-eyed sample'
        assert self.available
        assert 0 <= self.now - self.targets_time <= 0.6
        assert intent.target.window == self.window
        assert any(
            t.identity == intent.target.identity
            and t.revision == intent.target.revision
            and t.window == intent.target.window
            for t in self.targets
        ), 'the target must still be in the current snapshot'
        assert not session.cancelled
        if not session.manual_choice:
            box = intent.target.bounds  # Own arithmetic: the oracle must not share Rect.distance.
            distance = math.hypot(
                max(box.x - self.sample.x, 0, self.sample.x - box.x - box.width),
                max(box.y - self.sample.y, 0, self.sample.y - box.y - box.height),
            )
            assert distance <= REACH_CAP, 'a target out of reach was activated'
        self.intents.append(intent)
        assert engine.release(self.now) is None  # The hold is over
        assert not engine.view()['active']


@given(programs)
def test_engine_invariants_hold_for_any_sequence_of_operations(program):
    replay(program)


def test_the_search_reaches_activations():
    """A non-vacuity check: a good share of generated programs end in a real activation."""
    from hypothesis import find

    harness = find(
        programs,
        lambda program: replay(program).intents,
        settings=settings(max_examples=2000, database=None, deadline=None, derandomize=True),
    )
    assert harness


def replay(program) -> 'Harness':
    harness = Harness()
    for step, rescan, (name, *args) in program:
        harness.now += step
        if rescan and name not in ('context', 'sample'):
            harness.rescan()
            harness.retrack()
        harness.apply(name, *args)
    return harness


def test_the_harness_reaches_an_activation():
    """Guards against a vacuous property: a plain hold-and-release does produce an intent."""
    program = [
        (0.0, True, ('context', 'w1', [('a', 'w1', 'r1', 100.0, 100.0)], True, 0.0)),
        (0.0, True, ('sample', 110.0, 105.0, True, False, 20.0, 0.0)),
        (0.0, True, ('press',)),
        (0.2, True, ('sample', 110.0, 105.0, True, False, 20.0, 0.0)),
        (0.0, True, ('release',)),
    ]
    harness = replay(program)
    assert len(harness.intents) == 1


def ready_engine(identity='a', x=100.0, y=100.0) -> tuple[SonarEngine, TargetCandidate, float]:
    engine = SonarEngine(acquisition_ms=0, hysteresis_ms=0)
    chosen = target(identity, 'w1', 'r1', x, y)
    now = 50.0
    engine.context('w1', [chosen], now, True)
    engine.observe(GazeSample(now, x + 5, y + 5, True, uncertainty=20), now)
    engine.press(now)
    engine.tick(now + 0.01)
    assert engine.session
    assert engine.session.ready
    return engine, chosen, now + 0.01


def test_a_ready_gesture_activates_exactly_once():
    engine, chosen, now = ready_engine()
    intent = engine.release(now)
    assert intent is not None
    assert intent.target == chosen
    assert engine.release(now) is None


@given(
    far=st.floats(REACH_CAP + 60, 5000, allow_nan=False),
    sign=st.sampled_from([-1, 1]),
    axis=st.sampled_from(['x', 'y']),
)
def test_a_target_that_left_reach_is_never_activated(far, sign, axis):
    engine, _, now = ready_engine()
    x, y = (100 + sign * far, 100) if axis == 'x' else (100, 100 + sign * far)
    now += 0.02
    engine.observe(GazeSample(now, x, y, True, uncertainty=20), now)
    assert engine.release(now) is None


@given(gap=st.floats(AGE + 1e-3, 30, allow_nan=False))
@example(gap=AGE + 0.001)
def test_a_stale_sample_never_activates(gap):
    engine, _, now = ready_engine()
    assert engine.release(now + gap) is None


@given(st.sampled_from([-1, 1]), st.floats(0, 0.1, allow_nan=False))
def test_release_after_scroll_never_activates(direction, delay):
    engine, _, now = ready_engine()
    assert engine.scroll(direction, now)
    now += delay
    engine.observe(GazeSample(now, 105, 105, True, uncertainty=20), now)
    assert engine.release(now) is None


def test_blink_before_release_never_activates():
    engine, _, now = ready_engine()
    engine.observe(GazeSample(now + 0.01, 105, 105, True, blink=True), now + 0.01)
    assert engine.release(now + 0.02) is None


@given(st.floats(0.001, 5, allow_nan=False))
def test_a_clock_that_goes_backwards_cancels_the_gesture(delta):
    engine, _, now = ready_engine()
    engine.tick(now - delta)
    assert not engine.view()['active']
    assert engine.release(now - delta) is None


@given(st.sampled_from(['cancel', 'pause', 'configure', 'window']))
def test_every_cancellation_path_clears_the_preview(path):
    engine, _, now = ready_engine()
    if path == 'cancel':
        engine.cancel('Escape')
    elif path == 'pause':
        engine.pause()
    elif path == 'configure':
        engine.configure(100, 100, 150, 80)
    else:
        engine.context('w2', [], now, True)
    view = engine.view()
    assert not view['active']
    assert not view['ready']
    assert view['selected'] is None
    assert engine.release(now) is None


@given(
    st.lists(
        st.tuples(st.integers(-3, 12), st.booleans()),
        max_size=40,
    ),
    st.booleans(),
)
def test_dispatcher_runs_each_session_at_most_once(attempts, enabled):
    executed: list[int] = []
    dispatcher = ActionDispatcher(lambda intent: executed.append(intent.session), enabled=enabled)
    chosen = target('a', 'w1', 'r1', 0, 0)
    for number, missing in attempts:
        before = dispatcher.last_session
        ran = dispatcher.dispatch(None if missing else ActionIntent(number, chosen, 1.0))
        if ran:
            assert enabled
            assert number > before
        assert dispatcher.last_session >= before
    assert len(executed) == len(set(executed))
    assert executed == sorted(executed)
    if not enabled:
        assert executed == []


@given(
    x=st.floats(-1e6, 1e6, allow_nan=False),
    y=st.floats(-1e6, 1e6, allow_nan=False),
    rect=st.tuples(
        st.floats(-1e3, 1e3, allow_nan=False),
        st.floats(-1e3, 1e3, allow_nan=False),
        st.floats(1e-3, 1e3, allow_nan=False),
        st.floats(1e-3, 1e3, allow_nan=False),
    ),
)
def test_rect_distance_is_zero_exactly_when_the_point_is_inside(x, y, rect):
    bounds = Rect(*rect)
    distance = bounds.distance(x, y)
    assert distance >= 0
    inside = bounds.x <= x <= bounds.x + bounds.width and bounds.y <= y <= bounds.y + bounds.height
    assert (distance == 0) == inside
    assert bounds.usable()


number_like = st.one_of(
    st.floats(),
    st.integers(),
    st.integers(min_value=10**400, max_value=10**401),
    st.text(max_size=3),
    st.none(),
    st.booleans(),
)


@given(
    st.fixed_dictionaries(
        {},
        optional={
            'identity': number_like,
            'window': number_like,
            'revision': number_like,
            'label': number_like,
            'bounds': st.one_of(
                st.fixed_dictionaries(
                    {
                        'x': number_like,
                        'y': number_like,
                        'width': number_like,
                        'height': number_like,
                    }
                ),
                number_like,
                st.lists(number_like, max_size=4),
            ),
        },
    )
)
def test_untrusted_target_dicts_either_parse_to_usable_bounds_or_raise_cleanly(value):
    try:
        parsed = TargetCandidate.from_dict(value)
    except (KeyError, TypeError, ValueError, OverflowError):
        return  # desktop_link catches exactly these
    assert parsed.bounds.usable()
    assert len(parsed.label) <= 100
