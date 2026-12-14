import math

class OneEuroFilter:
    """
    One Euro Filter for smoothing noisy signals (like webcam pupil tracking).
    See: http://cristal.univ-lille.fr/~casiez/1euro/
    """
    def __init__(self, t0, x0, dx0=0.0, min_cutoff=1.0, beta=0.0, d_cutoff=1.0):
        self.min_cutoff = min_cutoff
        self.beta = beta
        self.d_cutoff = d_cutoff
        
        self.x_prev = x0
        self.dx_prev = dx0
        self.t_prev = t0

    def alpha(self, cutoff, dt):
        tau = 1.0 / (2 * math.pi * cutoff)
        return 1.0 / (1.0 + tau / dt)

    def __call__(self, t, x):
        dt = t - self.t_prev
        if dt <= 0:
            return x # Prevent division by zero
            
        # The filtered derivative of the signal.
        alpha_d = self.alpha(self.d_cutoff, dt)
        dx = (x - self.x_prev) / dt
        dx_hat = alpha_d * dx + (1 - alpha_d) * self.dx_prev

        # The filtered signal.
        cutoff = self.min_cutoff + self.beta * abs(dx_hat)
        alpha_x = self.alpha(cutoff, dt)
        x_hat = alpha_x * x + (1 - alpha_x) * self.x_prev

        # Update previous values.
        self.x_prev = x_hat
        self.dx_prev = dx_hat
        self.t_prev = t

        return x_hat

class PointSmoother:
    """Wrapper to smooth 2D points"""
    def __init__(self, min_cutoff=0.1, beta=0.5, screen_w=1920, screen_h=1080, asymmetric=True):
        self.filter_x = None
        self.filter_y = None
        self.screen_w = screen_w
        self.screen_h = screen_h
        self.asymmetric = asymmetric
        self.min_cutoff = min_cutoff
        self.beta = beta
        
        self.min_cutoff_x = min_cutoff
        # Route 5: Reduce Y-axis smoothing penalty from 2.0x to 1.2x
        self.min_cutoff_y = min_cutoff * 1.2 if asymmetric else min_cutoff
        
        # Mathematically normalize beta against pixel dimensions
        self.beta_x = beta / float(screen_w)
        # Apply stronger beta dampening on Y axis if asymmetric
        self.beta_y = (beta * 0.8) / float(screen_h) if asymmetric else (beta / float(screen_h))

    def configure(self, min_cutoff=None, beta=None):
        if min_cutoff is not None:
            self.min_cutoff = min_cutoff
        if beta is not None:
            self.beta = beta
        self.min_cutoff_x = self.min_cutoff
        self.min_cutoff_y = self.min_cutoff * (1.2 if self.asymmetric else 1.0)
        self.beta_x = self.beta / float(self.screen_w)
        self.beta_y = self.beta * (0.8 if self.asymmetric else 1.0) / float(self.screen_h)
        for current, cutoff, gain in ((self.filter_x, self.min_cutoff_x, self.beta_x),
                                      (self.filter_y, self.min_cutoff_y, self.beta_y)):
            if current:
                current.min_cutoff = cutoff
                current.beta = gain

    def reset(self):
        self.filter_x = self.filter_y = None

    def update(self, t, pt):
        if self.filter_x and t - self.filter_x.t_prev > 0.25:
            self.reset()
        if self.filter_x is None:
            self.filter_x = OneEuroFilter(t, pt[0], min_cutoff=self.min_cutoff_x, beta=self.beta_x)
            self.filter_y = OneEuroFilter(t, pt[1], min_cutoff=self.min_cutoff_y, beta=self.beta_y)
            return pt
            
        x = self.filter_x(t, pt[0])
        y = self.filter_y(t, pt[1])
        return (x, y)
