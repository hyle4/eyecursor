"""Optional baseline dwell detection; only the caller dispatches actions."""
import math
import time


class ActionManager:
    def __init__(self, mouse_controller=None, dwell_time=1.5, drift_tolerance=30.0, clock=time.monotonic):
        self.mouse = mouse_controller  # Compatibility only; never used to dispatch.
        self.dwell_time = dwell_time
        self.drift_tolerance = drift_tolerance
        self.clock = clock
        self.scroll_mode = False
        self.reset()

    def reset(self):
        self.anchor_x = self.anchor_y = self.dwell_start_time = None
        self.fired = False

    def update(self, x, y, blink=False):
        if blink or x is None or y is None or not all(math.isfinite(v) for v in (x, y)):
            self.reset()
            return False
        now = self.clock()
        if self.anchor_x is None or math.hypot(x - self.anchor_x, y - self.anchor_y) > self.drift_tolerance:
            self.anchor_x, self.anchor_y, self.dwell_start_time = x, y, now
            self.fired = False
            return False
        if not self.fired and now - self.dwell_start_time >= self.dwell_time:
            self.fired = True
            return True
        return False
