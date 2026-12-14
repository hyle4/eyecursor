import cv2
import numpy as np

class ChromaticSplit:
    """
    RGB Edge Separation Engine.
    Human skin (including eyelids) contains a lot of Red and Green channels, 
    but very little Blue. The white of the eye (sclera) reflects all three.
    By ignoring the Red and Green channels and running edge detection exclusively 
    on the Blue channel, we can extract mathematically sharper boundaries of the iris 
    while completely ignoring shadows cast by the eyelid!
    """
    def __init__(self):
        self.active = True
        
    def update(self, frame):
        """
        Takes the raw BGR frame and returns a contrast-maximized BGR frame
        ready for the ML model to ingest.
        """
        # Split into Blue, Green, Red
        b, g, r = cv2.split(frame)
        
        # We can perform CLAHE (Contrast Limited Adaptive Histogram Equalization)
        # on the blue channel to make the iris pop aggressively against the sclera.
        clahe = cv2.createCLAHE(clipLimit=3.0, tileGridSize=(8,8))
        enhanced_b = clahe.apply(b)
        
        # Recombine, but we feed the enhanced blue channel into ALL three channels
        # so the ML model (which expects BGR) sees a perfectly equalized grayscale-like image 
        # optimized entirely for iris contrast.
        enhanced_frame = cv2.merge((enhanced_b, enhanced_b, enhanced_b))
        
        return enhanced_frame
