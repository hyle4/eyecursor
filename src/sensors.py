import threading
import time
import subprocess
import glob
import cv2
import numpy as np

class SensorManager:
    def __init__(self):
        self.wifi_ssid = "Unknown"
        self.screen_brightness = 1.0
        self.ambient_luminance = 128.0
        self.depth_scale = 1.0
        self.running = True
        
        self.thread = threading.Thread(target=self._poll_slow_sensors, daemon=True)
        self.thread.start()
        
    def _poll_slow_sensors(self):
        while self.running:
            # Poll WiFi (slow OS call)
            try:
                ssid = subprocess.check_output(['iwgetid', '-r'], stderr=subprocess.DEVNULL).decode('utf-8').strip()
                if ssid:
                    self.wifi_ssid = ssid
            except Exception:
                pass
                
            # Poll Brightness
            try:
                paths = glob.glob("/sys/class/backlight/*/actual_brightness")
                if paths:
                    with open(paths[0], "r") as f:
                        self.screen_brightness = float(f.read().strip())
            except Exception:
                pass
                
            time.sleep(2.0) # Poll every 2 seconds
            
    def update_from_frame(self, frame, depth):
        """Called from the fast OpenCV loop"""
        try:
            small = cv2.resize(frame, (64, 48))
            gray = cv2.cvtColor(small, cv2.COLOR_BGR2GRAY)
            self.ambient_luminance = float(np.mean(gray))
            self.depth_scale = float(depth)
        except Exception:
            pass
            
    def stop(self):
        self.running = False
