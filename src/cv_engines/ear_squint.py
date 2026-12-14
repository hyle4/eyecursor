import math

class EARSquint:
    """
    Eye Aspect Ratio (EAR) Squint Detector.
    Calculates the distance between the upper and lower eyelids.
    If the EAR drops below a threshold, the user is squinting or looking down,
    which means the ML model is likely failing due to occlusion.
    """
    def __init__(self, upper_idx=159, lower_idx=145, threshold=0.015):
        self.upper_idx = upper_idx
        self.lower_idx = lower_idx
        self.threshold = threshold
        
    def update(self, landmarks):
        if landmarks is None or len(landmarks) < 468:
            return 1.0 # No penalty
            
        upper_y = landmarks[self.upper_idx, 1]
        lower_y = landmarks[self.lower_idx, 1]
        
        ear = abs(lower_y - upper_y)
        
        # If ear is large (eyes wide open), multiplier is 1.0
        # If ear is small (squinting), multiplier drops towards 0.0
        if ear < self.threshold:
            # Scale from 0.0 to 1.0 based on how closed it is
            multiplier = ear / self.threshold
            # Clamp to prevent complete deadness, maybe 0.2 min
            return max(0.2, multiplier)
            
        return 1.0
