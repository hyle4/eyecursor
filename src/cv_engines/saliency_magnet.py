import multiprocessing
import time
import numpy as np
import cv2
import os

def saliency_worker(cursor_pos_dict, magnet_vector_dict, screen_w, screen_h):
    """
    Runs in a completely separate process to avoid blocking the main Python GIL.
    Captures the screen at 1Hz, finds high-contrast UI elements (buttons/text),
    and calculates a 'gravity' vector pulling the cursor toward the nearest element.
    """
    try:
        from mss import mss
    except ImportError:
        # Fallback if mss is not installed
        return
        
    sct = mss()
    monitor = sct.monitors[1] # Primary monitor
    
    while True:
        try:
            # Capture screen
            sct_img = sct.grab(monitor)
            img = np.array(sct_img)
            gray = cv2.cvtColor(img, cv2.COLOR_BGRA2GRAY)
            
            # Downsample heavily for performance (we only need rough button blobs)
            small = cv2.resize(gray, (screen_w // 10, screen_h // 10))
            
            # Canny Edge detection to find UI boundaries
            edges = cv2.Canny(small, 50, 150)
            
            # Find coordinates of all edges
            y_coords, x_coords = np.nonzero(edges)
            
            if len(x_coords) > 0 and 'x' in cursor_pos_dict:
                # Get current virtual cursor position
                cx = cursor_pos_dict['x'] / 10.0
                cy = cursor_pos_dict['y'] / 10.0
                
                # Calculate distances to all edges
                dx = x_coords - cx
                dy = y_coords - cy
                distances = np.sqrt(dx**2 + dy**2)
                
                # Find nearest edge within "gravity radius" (e.g. 200px -> 20 units)
                valid = distances < 20.0
                if np.any(valid):
                    nearest_idx = np.argmin(distances)
                    if distances[nearest_idx] > 2.0: # Don't pull if already there
                        pull_x = dx[nearest_idx] * 0.5 # Gravity strength
                        pull_y = dy[nearest_idx] * 0.5
                        
                        magnet_vector_dict['dx'] = float(pull_x * 10.0)
                        magnet_vector_dict['dy'] = float(pull_y * 10.0)
                        
            time.sleep(1.0) # Run at 1Hz
        except Exception:
            time.sleep(1.0)

class SaliencyMagnet:
    def __init__(self, screen_w, screen_h):
        self.manager = multiprocessing.Manager()
        self.cursor_pos = self.manager.dict({'x': screen_w/2, 'y': screen_h/2})
        self.magnet_vector = self.manager.dict({'dx': 0.0, 'dy': 0.0})
        
        self.process = multiprocessing.Process(
            target=saliency_worker,
            args=(self.cursor_pos, self.magnet_vector, screen_w, screen_h),
            daemon=True
        )
        self.process.start()
        
    def update(self, cursor_x, cursor_y):
        # Feed current position to the worker
        self.cursor_pos['x'] = cursor_x
        self.cursor_pos['y'] = cursor_y
        
        # Extract gravity pull
        pull_dx = self.magnet_vector.get('dx', 0.0)
        pull_dy = self.magnet_vector.get('dy', 0.0)
        
        # Decay the vector so it doesn't pull forever if the worker hangs
        self.magnet_vector['dx'] = pull_dx * 0.5
        self.magnet_vector['dy'] = pull_dy * 0.5
        
        return pull_dx, pull_dy
        
    def stop(self):
        if self.process.is_alive():
            self.process.terminate()
