# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""Property tests for One Euro smoothing and its parameter validation."""

import math

import pytest

pytest.importorskip('hypothesis')
from hypothesis import example, given
from hypothesis import strategies as st

from eyecursor.filters import OneEuroFilter, PointSmoother, check_beta, check_cutoff

coordinate = st.floats(-1e6, 1e6, allow_nan=False, allow_infinity=False)
gap = st.floats(1e-6, 0.2, allow_nan=False)  # within the smoother's 0.25 s stream gap
positive = st.floats(1e-6, 1e4, allow_nan=False)
bad_numbers = st.one_of(
    st.just(float('nan')),
    st.just(float('inf')),
    st.just(float('-inf')),
    st.booleans(),
    st.none(),
    st.text(max_size=4),
    st.lists(st.integers(), max_size=2),
)


@given(
    st.lists(st.tuples(gap, coordinate), min_size=1, max_size=40),
    coordinate,
    positive,
    st.floats(0, 1e3, allow_nan=False),
)
def test_finite_input_gives_finite_output_inside_the_hull_of_the_samples(
    samples, first, cutoff, beta
):
    smoother = OneEuroFilter(0.0, first, min_cutoff=cutoff, beta=beta)
    now, low, high = 0.0, first, first
    for step, value in samples:
        now += step
        low, high = min(low, value), max(high, value)
        result = smoother(now, value)
        assert math.isfinite(result)
        tolerance = 1e-9 * max(1.0, abs(low), abs(high))
        assert low - tolerance <= result <= high + tolerance  # A weighted mean never overshoots


@given(
    st.lists(st.tuples(gap, coordinate, coordinate), min_size=1, max_size=40),
    positive,
    st.floats(0, 100, allow_nan=False),
    st.booleans(),
)
def test_point_smoother_output_is_finite(points, cutoff, beta, asymmetric):
    smoother = PointSmoother(cutoff, beta, 1920, 1080, asymmetric)
    now = 0.0
    for step, x, y in points:
        now += step
        out = smoother.update(now, (x, y))
        assert all(math.isfinite(v) for v in out)


@given(
    st.lists(st.tuples(gap, coordinate, coordinate), min_size=2, max_size=20),
    st.floats(0.3, 5, allow_nan=False),
)
def test_a_pause_longer_than_the_stream_gap_restarts_the_stream(points, pause):
    smoother = PointSmoother()
    now = 0.0
    for step, x, y in points:
        now += step
        smoother.update(now, (x, y))
    now += pause
    assert smoother.update(now, (123.0, 456.0)) == (123.0, 456.0)


@given(coordinate, coordinate, st.floats(-1e3, 0, allow_nan=False))
def test_time_that_does_not_advance_returns_the_input_and_keeps_state(x0, x1, back):
    smoothing = OneEuroFilter(10.0, x0)
    assert smoothing(10.0 + back, x1) == x1
    assert smoothing.x_prev == x0
    assert smoothing.t_prev == 10.0


@given(st.sampled_from([float('nan'), float('inf'), float('-inf')]), coordinate)
def test_a_non_finite_sample_never_poisons_the_filter(value, first):
    smoothing = OneEuroFilter(0.0, first)
    smoothing(0.1, first + 1)
    before = smoothing.x_prev
    assert smoothing(0.2, value) == before
    assert smoothing.x_prev == before
    assert smoothing.t_prev == 0.1
    assert math.isfinite(smoothing(0.3, first))


@given(st.one_of(st.floats(max_value=0, allow_nan=False), bad_numbers))
def test_invalid_cutoffs_raise_value_error(value):
    with pytest.raises(ValueError, match='min_cutoff'):
        check_cutoff('min_cutoff', value)
    with pytest.raises(ValueError, match='must'):
        OneEuroFilter(0.0, 0.0, min_cutoff=value)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match='must'):
        PointSmoother(min_cutoff=value)  # type: ignore[arg-type]


@given(st.one_of(st.floats(max_value=-1e-12, allow_nan=False), bad_numbers))
def test_invalid_beta_raises_value_error(value):
    with pytest.raises(ValueError, match='beta'):
        check_beta(value)
    with pytest.raises(ValueError, match='must'):
        PointSmoother(beta=value)  # type: ignore[arg-type]


@given(st.one_of(st.floats(max_value=0, allow_nan=False), bad_numbers))
def test_invalid_screen_sizes_raise_value_error(value):
    with pytest.raises(ValueError, match='must'):
        PointSmoother(screen_w=value)  # type: ignore[arg-type]
    with pytest.raises(ValueError, match='must'):
        PointSmoother(screen_h=value)  # type: ignore[arg-type]


bad_values = bad_numbers.filter(lambda value: value is not None)  # None means "leave unchanged"


@given(bad_values, bad_values, positive, st.floats(0, 100, allow_nan=False))
def test_a_rejected_configure_changes_nothing(cutoff, beta, good_cutoff, good_beta):
    smoother = PointSmoother(good_cutoff, good_beta)
    smoother.update(0.0, (10.0, 10.0))
    before = (smoother.min_cutoff, smoother.beta, smoother.filter_x.min_cutoff)
    with pytest.raises(ValueError, match='must'):
        smoother.configure(min_cutoff=cutoff, beta=beta)
    assert (smoother.min_cutoff, smoother.beta, smoother.filter_x.min_cutoff) == before
    with pytest.raises(ValueError, match='must'):
        smoother.configure(min_cutoff=good_cutoff, beta=beta)
    assert (smoother.min_cutoff, smoother.beta, smoother.filter_x.min_cutoff) == before


@given(positive, st.floats(0, 100, allow_nan=False))
def test_configure_reaches_the_live_filters(cutoff, beta):
    smoother = PointSmoother()
    smoother.update(0.0, (1.0, 1.0))
    smoother.configure(cutoff, beta)
    assert smoother.filter_x.min_cutoff == pytest.approx(cutoff)
    assert smoother.filter_y.min_cutoff == pytest.approx(cutoff * 1.2)
    assert smoother.filter_x.beta == pytest.approx(beta / 1920)


def test_huge_finite_coordinates_do_not_poison_the_filter():
    smoothing = OneEuroFilter(0.0, 0.0)
    smoothing(0.01, 1.7e307)
    assert math.isfinite(smoothing(0.02, 1.0))


# Regression tests for findings fixed after the property tests exposed them.
@given(st.integers(min_value=10**400, max_value=10**401))
@example(10**400)
def test_huge_integers_are_value_errors_not_overflow_errors(value):
    with pytest.raises(ValueError, match='must'):
        check_cutoff('min_cutoff', value)


def test_a_nan_first_point_does_not_poison_the_stream():
    smoother = PointSmoother()
    smoother.update(0.0, (float('nan'), 1.0))
    x, _ = smoother.update(0.01, (1.0, 1.0))
    assert math.isfinite(x)
