# SPDX-FileCopyrightText: Copyright 2026 Eyecursor Sonar contributors
#
# SPDX-License-Identifier: GPL-3.0-or-later

"""One Euro smoothing for gaze points, with validated parameters."""

import math


def _number(name: str, value: object) -> float:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f'{name} must be a number')
    try:
        number = float(value)
    except OverflowError:  # an int too large for a float
        raise ValueError(f'{name} must be finite') from None
    if not math.isfinite(number):
        raise ValueError(f'{name} must be finite')
    return number


def check_cutoff(name: str, value: object) -> float:
    """Return ``value`` as a float if it is a finite cutoff frequency above zero."""
    number = _number(name, value)
    if number <= 0:
        raise ValueError(f'{name} must be greater than 0')
    return number


def check_beta(value: object) -> float:
    """Return ``value`` as a float if it is a finite, non-negative speed coefficient."""
    number = _number('beta', value)
    if number < 0:
        raise ValueError('beta must not be negative')
    return number


class OneEuroFilter:
    """
    One Euro Filter for smoothing noisy signals (like webcam pupil tracking).
    See: http://cristal.univ-lille.fr/~casiez/1euro/
    """

    def __init__(
        self,
        t0: float,
        x0: float,
        dx0: float = 0.0,
        min_cutoff: float = 1.0,
        beta: float = 0.0,
        d_cutoff: float = 1.0,
    ) -> None:
        self.min_cutoff = check_cutoff('min_cutoff', min_cutoff)
        self.beta = check_beta(beta)
        self.d_cutoff = check_cutoff('d_cutoff', d_cutoff)

        self.x_prev = x0
        self.dx_prev = dx0
        self.t_prev = t0

    def alpha(self, cutoff: float, dt: float) -> float:
        """Smoothing factor for ``cutoff`` Hz over ``dt`` seconds."""
        tau = 1.0 / (2 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def __call__(self, t: float, x: float) -> float:
        dt = t - self.t_prev
        if not math.isfinite(dt) or dt <= 0:
            return x  # Prevent division by zero
        if not math.isfinite(x):
            return self.x_prev  # A bad sample must not poison the filter state

        # The filtered derivative of the signal.
        alpha_d = self.alpha(self.d_cutoff, dt)
        dx = (x - self.x_prev) / dt
        dx_hat = alpha_d * dx + (1 - alpha_d) * self.dx_prev

        # The filtered signal.
        cutoff = self.min_cutoff + self.beta * abs(dx_hat)
        alpha_x = self.alpha(cutoff, dt)
        x_hat = alpha_x * x + (1 - alpha_x) * self.x_prev
        if not (math.isfinite(dx_hat) and math.isfinite(x_hat)):
            # A jump too large for floating point: restart from this sample instead of storing
            # an infinite derivative or a NaN position.
            self.x_prev, self.dx_prev, self.t_prev = x, 0.0, t
            return x

        # Update previous values.
        self.x_prev = x_hat
        self.dx_prev = dx_hat
        self.t_prev = t

        return x_hat


class PointSmoother:
    """Wrapper to smooth 2D points"""

    def __init__(
        self,
        min_cutoff: float = 0.1,
        beta: float = 0.5,
        screen_w: float = 1920,
        screen_h: float = 1080,
        asymmetric: bool = True,
    ) -> None:
        self.filter_x: OneEuroFilter | None = None
        self.filter_y: OneEuroFilter | None = None
        self.screen_w = check_cutoff('screen_w', screen_w)
        self.screen_h = check_cutoff('screen_h', screen_h)
        self.asymmetric = asymmetric
        self.min_cutoff = check_cutoff('min_cutoff', min_cutoff)
        self.beta = check_beta(beta)
        self._derive()

    def _derive(self) -> None:
        self.min_cutoff_x = self.min_cutoff
        # Route 5: Reduce Y-axis smoothing penalty from 2.0x to 1.2x
        self.min_cutoff_y = self.min_cutoff * (1.2 if self.asymmetric else 1.0)
        # Mathematically normalize beta against pixel dimensions
        self.beta_x = self.beta / float(self.screen_w)
        # Apply stronger beta dampening on Y axis if asymmetric
        self.beta_y = self.beta * (0.8 if self.asymmetric else 1.0) / float(self.screen_h)

    def configure(self, min_cutoff: object = None, beta: object = None) -> None:
        """Change live parameters; invalid values raise ValueError and change nothing."""
        cutoff = self.min_cutoff if min_cutoff is None else check_cutoff('min_cutoff', min_cutoff)
        gain = self.beta if beta is None else check_beta(beta)
        self.min_cutoff, self.beta = cutoff, gain
        self._derive()
        for current, cutoff, gain in (
            (self.filter_x, self.min_cutoff_x, self.beta_x),
            (self.filter_y, self.min_cutoff_y, self.beta_y),
        ):
            if current:
                current.min_cutoff = cutoff
                current.beta = gain

    def reset(self) -> None:
        """Forget the last point so the next update starts a fresh stream."""
        self.filter_x = self.filter_y = None

    def update(self, t: float, pt: tuple[float, float]) -> tuple[float, float]:
        """Smooth one point captured at time ``t``."""
        if self.filter_x and t - self.filter_x.t_prev > 0.25:
            self.reset()
        if self.filter_x is None or self.filter_y is None:
            if not (math.isfinite(pt[0]) and math.isfinite(pt[1])):
                return pt  # Never seed a stream with a bad sample.
            self.filter_x = OneEuroFilter(t, pt[0], min_cutoff=self.min_cutoff_x, beta=self.beta_x)
            self.filter_y = OneEuroFilter(t, pt[1], min_cutoff=self.min_cutoff_y, beta=self.beta_y)
            return pt

        x = self.filter_x(t, pt[0])
        y = self.filter_y(t, pt[1])
        return (x, y)
