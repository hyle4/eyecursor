class Mapper:
    """
    Translates relative iris positions into velocity vectors.
    """
    def __init__(self, sensitivity=25.0, deadzone=0.15, resting_x=0.5, resting_y=0.4):
        self.sensitivity = sensitivity
        self.deadzone = deadzone
        self.resting_x = resting_x
        self.resting_y = resting_y
        
    def get_velocity(self, rel_iris_pos, invert_x=False, invert_y=False):
        """
        Takes relative iris position (0.0 to 1.0).
        Returns a velocity vector (dx, dy).
        """
        rel_x, rel_y = rel_iris_pos
        
        # Center around the resting position (e.g. resting_y=0.4 because iris sits higher)
        vx = rel_x - self.resting_x
        vy = rel_y - self.resting_y
        
        # Apply deadzone
        if abs(vx) < self.deadzone:
            vx = 0.0
        else:
            # Scale remaining range
            vx = (abs(vx) - self.deadzone) * (1 if vx > 0 else -1)
            
        if abs(vy) < self.deadzone:
            vy = 0.0
        else:
            vy = (abs(vy) - self.deadzone) * (1 if vy > 0 else -1)
            
        if invert_x:
            vx = -vx
        if invert_y:
            vy = -vy
            
        # Apply sensitivity mapping
        dx = vx * self.sensitivity
        dy = vy * self.sensitivity
        
        return dx, dy
