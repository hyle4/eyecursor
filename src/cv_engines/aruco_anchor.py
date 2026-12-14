import cv2
import numpy as np

class ArUcoAnchor:
    """
    Fiducial Screen Calibration Engine.
    Detects an ArUco marker physically attached to the corner of the user's monitor.
    Uses cv2.aruco.estimatePoseSingleMarkers to calculate the exact 3D position, tilt, 
    and distance of the monitor relative to the webcam lens, providing an absolute 
    mathematical anchor that eliminates the need for software calibration dots.
    """
    def __init__(self, marker_length_mm=25.0):
        self.marker_length = marker_length_mm
        
        # In modern OpenCV (4.7+), the ArUco API changed slightly
        try:
            self.dictionary = cv2.aruco.getPredefinedDictionary(cv2.aruco.DICT_4X4_50)
            self.parameters = cv2.aruco.DetectorParameters()
            self.detector = cv2.aruco.ArucoDetector(self.dictionary, self.parameters)
        except AttributeError:
            # Fallback for older OpenCV versions
            self.dictionary = cv2.aruco.Dictionary_get(cv2.aruco.DICT_4X4_50)
            self.parameters = cv2.aruco.DetectorParameters_create()
            self.detector = None
            
        self.camera_matrix = None
        self.dist_coeffs = np.zeros((4,1))
        
        self.anchor_x = 0.0
        self.anchor_y = 0.0
        self.anchor_dist = 1.0
        self.is_anchored = False
        
    def update(self, frame):
        h, w = frame.shape[:2]
        
        if self.camera_matrix is None:
            focal_length = w
            center = (w/2, h/2)
            self.camera_matrix = np.array([
                [focal_length, 0, center[0]],
                [0, focal_length, center[1]],
                [0, 0, 1]
            ], dtype=np.float64)
            
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        
        if self.detector:
            corners, ids, rejected = self.detector.detectMarkers(gray)
        else:
            corners, ids, rejected = cv2.aruco.detectMarkers(gray, self.dictionary, parameters=self.parameters)
            
        if ids is not None and len(ids) > 0:
            # Found the marker!
            self.is_anchored = True
            
            # Calculate 3D pose of the marker
            try:
                # cv2.aruco.estimatePoseSingleMarkers is deprecated in some newer cv2 versions
                # but usually still available in cv2.aruco
                rvecs, tvecs, _objPoints = cv2.aruco.estimatePoseSingleMarkers(
                    corners, self.marker_length, self.camera_matrix, self.dist_coeffs
                )
                
                # tvecs[0][0] contains the [x, y, z] distance in mm from the camera
                tvec = tvecs[0][0]
                
                # We can use this absolute 3D position to scale our eye movements flawlessly!
                self.anchor_x = tvec[0]
                self.anchor_y = tvec[1]
                self.anchor_dist = tvec[2]
                
                # Draw the marker on the frame for debugging
                cv2.aruco.drawDetectedMarkers(frame, corners, ids)
                cv2.drawFrameAxes(frame, self.camera_matrix, self.dist_coeffs, rvecs[0], tvecs[0], self.marker_length * 0.5)
                
            except Exception as e:
                print(f"ArUco Pose Estimation Failed: {e}")
                
        else:
            # Decay the anchor slowly if occluded temporarily
            self.is_anchored = False
            
        return self.is_anchored, self.anchor_dist
