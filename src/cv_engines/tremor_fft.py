import numpy as np

class TremorFFT:
    """
    Micro-Saccade Tremor Cancellation.
    Maintains a sliding window of recent coordinates, runs an FFT to detect high-frequency biological
    tremors, and applies a band-stop filter or dynamic hysteresis to eliminate the jitter.
    """
    def __init__(self, window_size=32):
        self.window_size = window_size
        self.history_x = []
        self.history_y = []
        self.tremor_magnitude = 0.0
        
    def update(self, x, y):
        self.history_x.append(x)
        self.history_y.append(y)
        
        if len(self.history_x) > self.window_size:
            self.history_x.pop(0)
            self.history_y.pop(0)
            
        if len(self.history_x) == self.window_size:
            # Run FFT to find tremor magnitude
            fft_x = np.fft.fft(self.history_x)
            fft_y = np.fft.fft(self.history_y)
            
            # Look at high frequencies (biological tremor usually > 10Hz)
            # In a 32 frame window at 30fps, the upper half of the FFT corresponds to 7.5Hz - 15Hz
            high_freq_mag_x = np.mean(np.abs(fft_x[self.window_size//4 : self.window_size//2]))
            high_freq_mag_y = np.mean(np.abs(fft_y[self.window_size//4 : self.window_size//2]))
            
            self.tremor_magnitude = (high_freq_mag_x + high_freq_mag_y) / 2.0
            
            # If tremor is high, we apply a deadband to the current coordinate
            if self.tremor_magnitude > 5.0: # Arbitrary threshold
                # Smooth heavily toward the median of the window
                med_x = np.median(self.history_x)
                med_y = np.median(self.history_y)
                # Blend the noisy current frame toward the stable median
                x = (x * 0.2) + (med_x * 0.8)
                y = (y * 0.2) + (med_y * 0.8)
                
        return x, y
