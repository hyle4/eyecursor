import json
import os
import time
import threading
import numpy as np
from sklearn.preprocessing import PolynomialFeatures
from sklearn.linear_model import LinearRegression

class SoulMapper:
    """
    Absolute Polynomial Regression Mapper (Route 12).
    Bypasses conflicting heuristics and learns a 2nd-degree polynomial curve 
    to map the raw ML output directly to the true OS screen coordinate based on 
    the physical curvature of the user's eyeball.
    """
    def __init__(self, data_path=os.path.expanduser("~/.eyecursor_soul_data.json")):
        self.data_path = data_path
        self.X_data = [] # [raw_x, raw_y]
        self.Y_data = [] # [true_x, true_y]
        
        # Linear Regression is mathematically stable at screen boundaries (extrapolation)
        # Degree 2 causes wild polynomial curves outside the training bounds (e.g. at the bottom of the screen)
        self.poly = PolynomialFeatures(degree=1)
        self.model_x = LinearRegression()
        self.model_y = LinearRegression()
        self.is_fitted = False
        
        self.running = True
        self.latest_raw_x = 0.0
        self.latest_raw_y = 0.0
        
        self.trackpad_active = False
        self.last_trackpad_time = 0.0
        self.last_virtual_move_time = 0.0
        self.last_x = None
        self.last_y = None
        
        self._load_data()
        self._fit_model()
        
        try:
            from pynput import mouse
            self.listener = mouse.Listener(on_click=self._on_click, on_move=self._on_move)
            self.listener.start()
        except ImportError:
            print("pynput not found. Soul Mapper background learning disabled.")
            self.listener = None
            
        # Background thread to refit the model every 10 seconds if new data exists
        self.train_thread = threading.Thread(target=self._background_trainer, daemon=True)
        self.last_train_len = len(self.X_data)
        self.train_thread.start()

    def notify_virtual_move(self):
        """Called by the main loop right before injecting a synthetic mouse event"""
        self.last_virtual_move_time = time.time()

    def _load_data(self):
        if os.path.exists(self.data_path):
            try:
                with open(self.data_path, 'r') as f:
                    data = json.load(f)
                    self.X_data = data.get("X", [])
                    self.Y_data = data.get("Y", [])
                print(f"Loaded {len(self.X_data)} soul data points.")
            except Exception as e:
                print(f"Failed to load soul data: {e}")

    def _save_data(self):
        try:
            # Keep max 500 points to prevent memory bloat and allow adapting to new postures
            if len(self.X_data) > 500:
                self.X_data = self.X_data[-500:]
                self.Y_data = self.Y_data[-500:]
                
            with open(self.data_path, 'w') as f:
                json.dump({"X": self.X_data, "Y": self.Y_data}, f)
        except Exception:
            pass

    def _fit_model(self):
        if len(self.X_data) < 10:
            self.is_fitted = False
            return
            
        X = np.array(self.X_data)
        Y = np.array(self.Y_data)
        
        try:
            X_poly = self.poly.fit_transform(X)
            self.model_x.fit(X_poly, Y[:, 0])
            self.model_y.fit(X_poly, Y[:, 1])
            self.is_fitted = True
        except Exception as e:
            print(f"Soul Mapper fit error: {e}")

    def _background_trainer(self):
        while self.running:
            if len(self.X_data) > self.last_train_len and len(self.X_data) >= 10:
                self._fit_model()
                self.last_train_len = len(self.X_data)
            time.sleep(5.0)

    def _on_move(self, x, y):
        # Movement detection is now handled directly in main.py via exact delta matching
        # to prevent the tracker from disabling itself
        pass

    def _on_click(self, x, y, button, pressed):
        if pressed:
            # We are using the trackpad! Save the raw ML vs True OS mapping
            self.X_data.append([self.latest_raw_x, self.latest_raw_y])
            self.Y_data.append([x, y])
            self._save_data()

    def is_user_controlling(self):
        if self.trackpad_active and (time.time() - self.last_trackpad_time < 2.0):
            return True
        self.trackpad_active = False
        return False
        
    def trigger_trackpad_override(self):
        self.trackpad_active = True
        self.last_trackpad_time = time.time()
        
    def update(self, raw_x, raw_y, true_cursor_x, true_cursor_y):
        self.latest_raw_x = raw_x
        self.latest_raw_y = raw_y
        
        self.last_x = true_cursor_x 
        self.last_y = true_cursor_y
        
        if self.is_fitted:
            X_poly = self.poly.transform([[raw_x, raw_y]])
            pred_x = self.model_x.predict(X_poly)[0]
            pred_y = self.model_y.predict(X_poly)[0]
            return pred_x, pred_y
        else:
            return raw_x, raw_y

    def stop(self):
        self.running = False
        if self.listener:
            self.listener.stop()
