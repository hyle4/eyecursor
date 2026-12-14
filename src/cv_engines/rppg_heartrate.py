import multiprocessing
import time
import numpy as np
import cv2

def rppg_worker(heartrate_val, frame_queue):
    """
    Remote Photoplethysmography (rPPG).
    Extracts microscopic color changes in the forehead skin to estimate heart rate.
    Uses Green channel tracking and FFT over a sliding window.
    """
    history = []
    window_size = 150 # 5 seconds at 30fps
    
    while True:
        try:
            frame = frame_queue.get(timeout=2.0)
            if frame is None:
                continue
                
            # Extract center forehead region (very rough heuristic)
            h, w = frame.shape[:2]
            cx, cy = w // 2, h // 4
            roi = frame[cy-20:cy+20, cx-20:cx+20]
            
            # Green channel is most sensitive to blood volume changes
            green_val = np.mean(roi[:, :, 1])
            history.append(green_val)
            
            if len(history) > window_size:
                history.pop(0)
                
            if len(history) == window_size:
                # Detrend
                mean_g = np.mean(history)
                detrended = history - mean_g
                
                # FFT
                fft = np.fft.fft(detrended)
                freqs = np.fft.fftfreq(window_size, d=1/30.0)
                
                # Filter for human heart rate range (0.8Hz - 3.0Hz) (48bpm - 180bpm)
                valid_idx = np.where((freqs > 0.8) & (freqs < 3.0))[0]
                if len(valid_idx) > 0:
                    best_idx = valid_idx[np.argmax(np.abs(fft[valid_idx]))]
                    hr_hz = freqs[best_idx]
                    bpm = hr_hz * 60.0
                    heartrate_val.value = float(bpm)
                    
        except Exception:
            time.sleep(0.1)

class rPPGHeartrate:
    def __init__(self):
        self.manager = multiprocessing.Manager()
        self.heartrate_val = self.manager.Value('d', 70.0) # Default 70bpm
        self.frame_queue = multiprocessing.Queue(maxsize=2)
        
        self.process = multiprocessing.Process(
            target=rppg_worker,
            args=(self.heartrate_val, self.frame_queue),
            daemon=True
        )
        self.process.start()
        self.frame_skip = 0
        
    def update(self, frame):
        self.frame_skip += 1
        if self.frame_skip % 2 == 0: # Only send every other frame to save IPC overhead
            if not self.frame_queue.full():
                # Send a tiny downsampled grayscale crop of the top center
                h, w = frame.shape[:2]
                crop = frame[0:h//3, w//3:2*w//3]
                small = cv2.resize(crop, (64, 64))
                try:
                    self.frame_queue.put_nowait(small)
                except Exception:
                    pass
        return self.heartrate_val.value
        
    def stop(self):
        if self.process.is_alive():
            self.process.terminate()
