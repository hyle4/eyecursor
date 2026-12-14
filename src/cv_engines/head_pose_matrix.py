import cv2
import numpy as np
import math

class HeadPoseMatrix:
    """
    Extracts the full 3D rotation matrix (Pitch, Yaw, Roll) from the 2D FaceMesh landmarks
    using cv2.solvePnP and a standard 3D skull model.
    """
    def __init__(self):
        # 3D model points of a generic face
        self.model_points = np.array([
            (0.0, 0.0, 0.0),             # Nose tip (33)
            (0.0, -330.0, -65.0),        # Chin (152)
            (-225.0, 170.0, -135.0),     # Left eye left corner (33 for eye, let's use 226)
            (225.0, 170.0, -135.0),      # Right eye right corner (263)
            (-150.0, -150.0, -125.0),    # Left Mouth corner (61)
            (150.0, -150.0, -125.0)      # Right mouth corner (291)
        ], dtype=np.float64)
        
        self.dist_coeffs = np.zeros((4,1)) # Assuming no lens distortion for simplicity
        
    def update(self, landmarks, frame_w, frame_h):
        if landmarks is None or len(landmarks) < 468:
            return 0.0, 0.0, 0.0
            
        # Extract 2D image points from MediaPipe (which are normalized 0-1)
        image_points = np.array([
            (landmarks[1][0] * frame_w, landmarks[1][1] * frame_h),     # Nose tip
            (landmarks[152][0] * frame_w, landmarks[152][1] * frame_h), # Chin
            (landmarks[226][0] * frame_w, landmarks[226][1] * frame_h), # Left eye edge
            (landmarks[263][0] * frame_w, landmarks[263][1] * frame_h), # Right eye edge
            (landmarks[61][0] * frame_w, landmarks[61][1] * frame_h),   # Left mouth
            (landmarks[291][0] * frame_w, landmarks[291][1] * frame_h)  # Right mouth
        ], dtype=np.float64)
        
        # Camera internals
        focal_length = frame_w
        center = (frame_w/2, frame_h/2)
        camera_matrix = np.array([
            [focal_length, 0, center[0]],
            [0, focal_length, center[1]],
            [0, 0, 1]
        ], dtype=np.float64)
        
        success, rotation_vector, translation_vector = cv2.solvePnP(
            self.model_points, image_points, camera_matrix, self.dist_coeffs, flags=cv2.SOLVEPNP_ITERATIVE
        )
        
        if success:
            rmat, _ = cv2.Rodrigues(rotation_vector)
            sy = math.sqrt(rmat[0,0] * rmat[0,0] + rmat[1,0] * rmat[1,0])
            singular = sy < 1e-6
            if not singular:
                x = math.atan2(rmat[2,1], rmat[2,2]) # Pitch
                y = math.atan2(-rmat[2,0], sy)       # Yaw
                z = math.atan2(rmat[1,0], rmat[0,0]) # Roll
            else:
                x = math.atan2(-rmat[1,2], rmat[1,1])
                y = math.atan2(-rmat[2,0], sy)
                z = 0
                
            # Return degrees
            return math.degrees(x), math.degrees(y), math.degrees(z)
        
        return 0.0, 0.0, 0.0
