class BlinkHealer:
    """
    Caches the pre-blink trajectory. If the ML model spits out a noisy coordinate
    right after the eye opens, we interpolate from the pre-blink trajectory 
    instead of teleporting the cursor.
    """
    def __init__(self, history_size=10):
        self.history_size = history_size
        self.x_history = []
        self.y_history = []
        self.was_blinking = False
        self.post_blink_frames = 0
        
    def update(self, x, y, is_blinking):
        if is_blinking:
            self.was_blinking = True
            return None, None # Don't return coords during blink
            
        if self.was_blinking:
            # Eye just opened
            self.post_blink_frames = 5 # Grace period frames
            self.was_blinking = False
            
        if self.post_blink_frames > 0:
            self.post_blink_frames -= 1
            # Interpolate based on history if available
            if len(self.x_history) >= 2:
                # Calculate average velocity before blink
                dx = sum(self.x_history[i] - self.x_history[i-1] for i in range(1, len(self.x_history))) / (len(self.x_history) - 1)
                dy = sum(self.y_history[i] - self.y_history[i-1] for i in range(1, len(self.y_history))) / (len(self.y_history) - 1)
                
                # Predict next point instead of trusting the ML model's first noisy frame
                pred_x = self.x_history[-1] + dx
                pred_y = self.y_history[-1] + dy
                
                self.x_history.append(pred_x)
                self.y_history.append(pred_y)
                if len(self.x_history) > self.history_size:
                    self.x_history.pop(0)
                    self.y_history.pop(0)
                return pred_x, pred_y
                
        # Normal tracking
        self.x_history.append(x)
        self.y_history.append(y)
        if len(self.x_history) > self.history_size:
            self.x_history.pop(0)
            self.y_history.pop(0)
            
        return x, y
