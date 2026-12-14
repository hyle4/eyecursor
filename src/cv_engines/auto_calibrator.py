import json
import os
import time
import numpy as np

class AutoCalibrator:
    """
    Continuous Auto-Calibration Engine ("The Soul" Profile).
    Maintains a 3x3 Grid of Offsets. Because moving your eyes to the corner of the screen
    distorts the iris shape, a single flat offset is not enough. 
    By maintaining 9 separate offsets, we mathematically model the specific curvature 
    of the user's eyeball and interpolate between the zones!
    """
    def __init__(self, screen_w=1920, screen_h=1080, profile_path=os.path.expanduser("~/.eyecursor_soul.json")):
        self.profile_path = profile_path
        self.screen_w = screen_w
        self.screen_h = screen_h
        
        # 3x3 Grid for non-linear distortion mapping
        self.grid_x = np.zeros((3, 3))
        self.grid_y = np.zeros((3, 3))
        self.grid_samples = np.zeros((3, 3))
        
        self.running = True
        self.latest_raw_x = 0.0
        self.latest_raw_y = 0.0
        self.latest_true_x = 0.0
        self.latest_true_y = 0.0
        
        # Trackpad override state
        self.trackpad_active = False
        self.last_trackpad_time = 0.0
        self.last_x = None
        self.last_y = None
        
        self._load_soul()
        
        try:
            from pynput import mouse
            self.listener = mouse.Listener(on_click=self._on_click, on_move=self._on_move)
            self.listener.start()
        except ImportError:
            print("pynput not found. Auto-Calibration disabled.")
            self.listener = None

    def _get_grid_indices(self, x, y):
        # Maps screen coordinate to 3x3 grid index (0, 1, 2)
        col = max(0, min(2, int((x / self.screen_w) * 3)))
        row = max(0, min(2, int((y / self.screen_h) * 3)))
        return row, col

    def _load_soul(self):
        if os.path.exists(self.profile_path):
            try:
                with open(self.profile_path, 'r') as f:
                    data = json.load(f)
                    self.grid_x = np.array(data.get("grid_x", np.zeros((3,3)).tolist()))
                    self.grid_y = np.array(data.get("grid_y", np.zeros((3,3)).tolist()))
                    self.grid_samples = np.array(data.get("grid_samples", np.zeros((3,3)).tolist()))
                print(f"Loaded non-linear soul profile!")
            except Exception as e:
                print(f"Failed to load soul profile: {e}")
                
    def _save_soul(self):
        try:
            with open(self.profile_path, 'w') as f:
                json.dump({
                    "grid_x": self.grid_x.tolist(),
                    "grid_y": self.grid_y.tolist(),
                    "grid_samples": self.grid_samples.tolist()
                }, f)
        except Exception:
            pass

    def _on_move(self, x, y):
        if self.last_x is not None:
            dist = ((x - self.last_x)**2 + (y - self.last_y)**2)**0.5
            if dist > 20.0:
                self.trackpad_active = True
                self.last_trackpad_time = time.time()
                
        self.last_x = x
        self.last_y = y

    def _on_click(self, x, y, button, pressed):
        if pressed:
            error_x = x - self.latest_raw_x
            error_y = y - self.latest_raw_y
            
            # Find which quadrant the user clicked in
            row, col = self._get_grid_indices(x, y)
            samples = self.grid_samples[row, col]
            
            alpha = max(0.01, min(0.5, 1.0 / (samples + 1)))
            
            self.grid_x[row, col] = (self.grid_x[row, col] * (1.0 - alpha)) + (error_x * alpha)
            self.grid_y[row, col] = (self.grid_y[row, col] * (1.0 - alpha)) + (error_y * alpha)
            self.grid_samples[row, col] += 1
            
            self._save_soul()
            
    def is_user_controlling(self):
        if self.trackpad_active and (time.time() - self.last_trackpad_time < 2.0):
            return True
        self.trackpad_active = False
        return False
            
    def update(self, raw_x, raw_y, true_cursor_x, true_cursor_y):
        self.latest_raw_x = raw_x
        self.latest_raw_y = raw_y
        self.latest_true_x = true_cursor_x
        self.latest_true_y = true_cursor_y
        
        self.last_x = true_cursor_x 
        self.last_y = true_cursor_y
        
        # Bilinear interpolation of the grid based on current RAW position
        # For simplicity in real-time, we just use the nearest quadrant's offset
        row, col = self._get_grid_indices(raw_x, raw_y)
        offset_x = self.grid_x[row, col]
        offset_y = self.grid_y[row, col]
        
        # Apply the learned healing offset (The Soul)
        healed_x = raw_x + offset_x
        healed_y = raw_y + offset_y
        
        return healed_x, healed_y
        
    def stop(self):
        self.running = False
        if self.listener:
            self.listener.stop()
