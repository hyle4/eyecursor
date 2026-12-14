import time
import math

class SaccadeDetector:
    """
    Detects high-velocity spikes in the absolute coordinate stream.
    When a saccade is detected, the cursor should instantly drop smoothing to 0 to warp,
    and when fixation occurs, smoothing should clamp hard.
    """
    def __init__(self, velocity_threshold=1500.0, max_history=5):
        self.velocity_threshold = velocity_threshold # Pixels per second
        self.history = []
        self.max_history = max_history
        self.is_saccading = False
        
    def update(self, current_time, x, y):
        self.history.append((current_time, x, y))
        if len(self.history) > self.max_history:
            self.history.pop(0)
            
        if len(self.history) < 2:
            return False, 0.0
            
        dt = current_time - self.history[-2][0]
        if dt <= 0:
            return False, 0.0
            
        dx = x - self.history[-2][1]
        dy = y - self.history[-2][2]
        dist = math.sqrt(dx*dx + dy*dy)
        
        velocity = dist / dt
        
        if velocity > self.velocity_threshold:
            self.is_saccading = True
        else:
            self.is_saccading = False
            
        return self.is_saccading, velocity
