import cv2
import numpy as np
import json
import os
import time
import threading
import queue
from dotenv import load_dotenv

# Load camera settings from a local .env file if present (never committed)
load_dotenv()

# Camera settings (configured via environment / .env file — see .env.example)
CAMERA_IP = os.environ.get("CAMERA_IP", "127.0.0.1")
CAMERA_PORT = int(os.environ.get("CAMERA_PORT", "554"))
CAMERA_USERNAME = os.environ.get("CAMERA_USERNAME", "admin")
CAMERA_PASSWORD = os.environ.get("CAMERA_PASSWORD", "")

# File to save zones
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ZONES_FILE = os.path.join(SCRIPT_DIR, "monitoring_zones.json")
# Debug flags
DEBUG_MODE = True  # Set to True to enable debug prints
FRAME_STATS = True  # Print frame statistics periodically


class FrameGrabber:
    """Thread-based frame grabber to reduce latency"""

    def __init__(self, cap):
        self.cap = cap
        self.queue = queue.Queue(maxsize=2)  # Keep 2 frames for better quality
        self.stopped = False
        self.frame_count = 0
        self.drop_count = 0
        self.last_frame_time = time.time()
        self.frame_interval = 0

    def start(self):
        self.thread = threading.Thread(target=self.update, daemon=True)
        self.thread.start()
        return self

    def update(self):
        while not self.stopped:
            if not self.cap.isOpened():
                if DEBUG_MODE:
                    print("[ERROR] Camera connection lost, attempting to reconnect...")
                time.sleep(0.5)
                continue

            ret, frame = self.cap.read()

            current_time = time.time()
            self.frame_interval = (current_time - self.last_frame_time) * 1000  # ms
            self.last_frame_time = current_time

            if not ret:
                if DEBUG_MODE:
                    print("[ERROR] Failed to grab frame")
                time.sleep(0.01)
                continue

            self.frame_count += 1

            # Always drop old frame if queue is full to reduce latency
            if self.queue.full():
                try:
                    self.queue.get_nowait()
                    self.drop_count += 1
                    if DEBUG_MODE and self.drop_count % 100 == 0:
                        print(f"[DEBUG] Dropped {self.drop_count} frames so far")
                except queue.Empty:
                    pass

            try:
                self.queue.put(frame, block=False)
            except queue.Full:
                pass

    def read(self):
        if self.stopped:
            return False, None

        try:
            frame = self.queue.get(timeout=1.0)
            return True, frame
        except queue.Empty:
            if DEBUG_MODE:
                print("[WARN] Frame queue empty")
            return False, None

    def stop(self):
        self.stopped = True
        if hasattr(self, 'thread') and self.thread.is_alive():
            self.thread.join(timeout=1.0)

    def get_stats(self):
        return {
            "frame_count": self.frame_count,
            "drop_count": self.drop_count,
            "frame_interval": self.frame_interval,
            "queue_size": self.queue.qsize()
        }


class ZoneDrawer:
    def __init__(self):
        self.cap = None
        self.grabber = None
        self.frame = None
        self.drawing = False
        self.current_zone_points = []
        self.zones = []
        self.zone_names = []
        self.selected_zone = -1
        self.dragging = False
        self.drag_point_index = -1
        self.original_width = 0
        self.original_height = 0
        self.start_time = time.time()
        self.debug_timer = time.time()

    def connect_to_camera(self):
        """Connect to the IP camera with raw native approach for maximum quality"""
        if DEBUG_MODE:
            print("[DEBUG] Attempting to connect to camera with maximum quality settings...")

        # Try this simple direct approach first - often works better than complex settings
        simple_url = f"rtsp://{CAMERA_USERNAME}:{CAMERA_PASSWORD}@{CAMERA_IP}:{CAMERA_PORT}/stream1"

        try:
            # Create a direct VideoCapture with minimal processing
            # This can sometimes preserve more of the original quality
            if DEBUG_MODE:
                print(f"[DEBUG] Using direct RTSP approach: {simple_url}")

            # Configure OpenCV to use the absolute minimum processing
            os.environ[
                "OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp|analyzeduration;0|fflags;nobuffer|flags;low_delay"

            self.cap = cv2.VideoCapture(simple_url, cv2.CAP_FFMPEG)

            # Force highest quality settings
            self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'H264'))

            # Check if we have a connection
            if self.cap.isOpened():
                # Try to get a frame to confirm connection
                ret, test_frame = self.cap.read()
                if ret and test_frame is not None:
                    if DEBUG_MODE:
                        print("[DEBUG] Direct connection successful!")

                    # Get the resolution
                    self.original_width = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                    self.original_height = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

                    if DEBUG_MODE:
                        print(f"[DEBUG] Camera connected. Resolution: {self.original_width}x{self.original_height}")
                        print(f"[DEBUG] FPS setting: {self.cap.get(cv2.CAP_PROP_FPS)}")

                    # Start frame grabber
                    self.grabber = FrameGrabber(self.cap).start()
                    return True
        except Exception as e:
            if DEBUG_MODE:
                print(f"[ERROR] Failed with direct approach: {str(e)}")

        # If direct approach failed, try using GStreamer for better decoding
        if cv2.getBuildInformation().find("GStreamer") != -1:
            try:
                # This pipeline tells GStreamer to preserve the raw quality
                gst_pipeline = (
                    f"rtspsrc location={simple_url} latency=0 "
                    f"! rtph264depay ! h264parse ! avdec_h264 ! videoconvert "
                    f"! video/x-raw,format=BGR ! appsink drop=false"
                )

                if DEBUG_MODE:
                    print(f"[DEBUG] Trying GStreamer pipeline: {gst_pipeline}")

                self.cap = cv2.VideoCapture(gst_pipeline, cv2.CAP_GSTREAMER)

                if self.cap.isOpened():
                    # Try to get a frame to confirm connection
                    ret, test_frame = self.cap.read()
                    if ret and test_frame is not None:
                        if DEBUG_MODE:
                            print("[DEBUG] GStreamer connection successful!")

                        # Get the resolution
                        self.original_width = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                        self.original_height = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

                        if DEBUG_MODE:
                            print(f"[DEBUG] Camera connected. Resolution: {self.original_width}x{self.original_height}")
                            print(f"[DEBUG] FPS setting: {self.cap.get(cv2.CAP_PROP_FPS)}")

                        # Start frame grabber
                        self.grabber = FrameGrabber(self.cap).start()
                        return True
            except Exception as e:
                if DEBUG_MODE:
                    print(f"[ERROR] Failed with GStreamer approach: {str(e)}")

        # Fallback to HTTP stream - might be higher quality in some cameras
        try:
            http_url = f"http://{CAMERA_USERNAME}:{CAMERA_PASSWORD}@{CAMERA_IP}/video"

            if DEBUG_MODE:
                print(f"[DEBUG] Trying HTTP stream: {http_url}")

            self.cap = cv2.VideoCapture(http_url, cv2.CAP_FFMPEG)

            if self.cap.isOpened():
                # Try to get a frame to confirm connection
                ret, test_frame = self.cap.read()
                if ret and test_frame is not None:
                    if DEBUG_MODE:
                        print("[DEBUG] HTTP connection successful!")

                    # Get the resolution
                    self.original_width = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                    self.original_height = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

                    if DEBUG_MODE:
                        print(f"[DEBUG] Camera connected. Resolution: {self.original_width}x{self.original_height}")
                        print(f"[DEBUG] FPS setting: {self.cap.get(cv2.CAP_PROP_FPS)}")

                    # Start frame grabber
                    self.grabber = FrameGrabber(self.cap).start()
                    return True
        except Exception as e:
            if DEBUG_MODE:
                print(f"[ERROR] Failed with HTTP approach: {str(e)}")

        print("[ERROR] Failed to connect to camera using any method")
        return False

    def load_zones(self):
        """Load previously saved zones if available"""
        if os.path.exists(ZONES_FILE):
            try:
                with open(ZONES_FILE, 'r') as f:
                    data = json.load(f)
                    self.zones = data.get('zones', [])
                    self.zone_names = data.get('names', [])

                    # Ensure we have names for all zones
                    while len(self.zone_names) < len(self.zones):
                        self.zone_names.append(f"Zone {len(self.zone_names) + 1}")

                    if DEBUG_MODE:
                        print(f"[DEBUG] Loaded {len(self.zones)} zones from file")
                    return True
            except Exception as e:
                if DEBUG_MODE:
                    print(f"[ERROR] Error loading zones: {e}")

        return False

    def save_zones(self):
        """Save zones to file"""
        data = {
            'zones': self.zones,
            'names': self.zone_names,
            'camera_resolution': {
                'width': self.original_width,
                'height': self.original_height
            }
        }
        try:
            with open(ZONES_FILE, 'w') as f:
                json.dump(data, f, indent=2)
            print(f"Saved {len(self.zones)} zones to file")
            return True
        except Exception as e:
            print(f"Error saving zones: {e}")

        return False

    def mouse_callback(self, event, x, y, flags, param):
        """Handle mouse events for drawing and editing zones"""
        # If we're near a point of an existing zone, allow dragging to edit
        if event == cv2.EVENT_LBUTTONDOWN:
            # Check if we're on a point of a zone to drag it
            for zone_idx, zone in enumerate(self.zones):
                for point_idx, point in enumerate(zone):
                    if abs(x - point[0]) < 10 and abs(y - point[1]) < 10:
                        self.dragging = True
                        self.selected_zone = zone_idx
                        self.drag_point_index = point_idx
                        if DEBUG_MODE:
                            print(f"[DEBUG] Dragging point {point_idx} of zone {zone_idx}")
                        return

            # If not dragging an existing point, begin drawing a new zone
            if not self.drawing:
                self.drawing = True
                self.current_zone_points = [(x, y)]
                if DEBUG_MODE:
                    print(f"[DEBUG] Started new zone at ({x}, {y})")
            else:
                # Add a point to current zone
                self.current_zone_points.append((x, y))
                if DEBUG_MODE:
                    print(f"[DEBUG] Added point ({x}, {y}) to current zone")

        # If dragging a point, update its position
        elif event == cv2.EVENT_MOUSEMOVE and self.dragging:
            if 0 <= self.selected_zone < len(self.zones) and 0 <= self.drag_point_index < len(
                    self.zones[self.selected_zone]):
                self.zones[self.selected_zone][self.drag_point_index] = (x, y)

        # End dragging on mouse up
        elif event == cv2.EVENT_LBUTTONUP and self.dragging:
            self.dragging = False
            self.drag_point_index = -1
            if DEBUG_MODE:
                print("[DEBUG] Stopped dragging point")

    def draw_zones(self):
        """Draw all zones on the frame"""
        # Draw existing zones
        for i, zone in enumerate(self.zones):
            color = (0, 255, 0) if i != self.selected_zone else (0, 0, 255)
            zone_array = np.array(zone, np.int32).reshape((-1, 1, 2))
            cv2.polylines(self.frame, [zone_array], True, color, 2)

            # Draw zone name
            if i < len(self.zone_names):
                cv2.putText(self.frame, self.zone_names[i],
                            (int(zone[0][0]), int(zone[0][1]) - 10),
                            cv2.FONT_HERSHEY_SIMPLEX, 1.0, color, 2)

            # Draw points for easier editing
            for point in zone:
                cv2.circle(self.frame, (int(point[0]), int(point[1])), 5, (255, 0, 0), -1)

        # Draw zone currently being created
        if self.drawing and len(self.current_zone_points) > 0:
            zone_array = np.array(self.current_zone_points, np.int32).reshape((-1, 1, 2))
            cv2.polylines(self.frame, [zone_array], False, (255, 255, 0), 2)

            # Draw points
            for point in self.current_zone_points:
                cv2.circle(self.frame, point, 5, (255, 0, 0), -1)

    def draw_instructions(self):
        """Draw instructions on the frame"""
        instructions = [
            "Controls:",
            "Left Click: Add point to zone",
            "Enter: Complete current zone",
            "N: Name the selected zone",
            "S: Save all zones",
            "D: Delete selected zone",
            "ESC: Exit"
        ]

        for i, text in enumerate(instructions):
            cv2.putText(self.frame, text, (10, 40 + i * 40),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 255), 2)

        # Add resolution information at the bottom
        resolution_text = f"Camera Resolution: {self.original_width}x{self.original_height}"
        cv2.putText(self.frame, resolution_text,
                    (10, self.frame.shape[0] - 20),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 255), 2)

    def run(self):
        """Main loop for the zone drawer tool"""
        # Create window first (before connecting)
        cv2.namedWindow("Zone Definition", cv2.WINDOW_NORMAL)

        # Show loading message
        loading_img = np.zeros((480, 640, 3), dtype=np.uint8)
        cv2.putText(loading_img, "Connecting to camera...", (50, 240),
                    cv2.FONT_HERSHEY_SIMPLEX, 1.0, (255, 255, 255), 2)
        cv2.imshow("Zone Definition", loading_img)
        cv2.waitKey(1)  # Update display

        if not self.connect_to_camera():
            cv2.putText(loading_img, "Failed to connect to camera!", (50, 280),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 255), 2)
            cv2.imshow("Zone Definition", loading_img)
            cv2.waitKey(3000)  # Wait 3 seconds
            cv2.destroyAllWindows()
            return False

        # Load existing zones
        self.load_zones()

        # Set mouse callback
        cv2.setMouseCallback("Zone Definition", self.mouse_callback)

        # Explicitly resize window to match camera resolution and maximize
        cv2.resizeWindow("Zone Definition", self.original_width, self.original_height)

        frame_count = 0
        start_time = time.time()
        fps = 0

        while True:
            start_process = time.time()

            # Read frame from camera using the thread-based grabber
            ret, self.frame = self.grabber.read()

            if not ret:
                if DEBUG_MODE:
                    print("[ERROR] Failed to get frame, trying again...")
                time.sleep(0.01)
                continue

            # Calculate FPS
            frame_count += 1
            if frame_count >= 10:
                end_time = time.time()
                fps = frame_count / (end_time - start_time)
                frame_count = 0
                start_time = time.time()

                # Print debug info periodically
                if DEBUG_MODE and FRAME_STATS:
                    stats = self.grabber.get_stats()
                    print(f"[STATS] FPS: {fps:.1f}, Frame interval: {stats['frame_interval']:.1f}ms, " +
                          f"Frames processed: {stats['frame_count']}, Frames dropped: {stats['drop_count']}")

            # Draw fps on frame
            cv2.putText(self.frame, f"FPS: {fps:.1f}",
                        (self.frame.shape[1] - 150, 30),
                        cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 255), 2)

            # Draw zones and instructions
            self.draw_zones()
            self.draw_instructions()

            # Display frame
            if self.frame is not None:
                cv2.imshow("Zone Definition", self.frame)

                # Force window to be correct size - resize if needed
                cv2.resizeWindow("Zone Definition", self.original_width, self.original_height)

            # Measure and log processing time if it's too long
            process_time = (time.time() - start_process) * 1000
            if process_time > 50 and DEBUG_MODE:  # Over 50ms is concerning
                print(f"[WARN] Frame processing took {process_time:.1f}ms")

            key = cv2.waitKey(1) & 0xFF

            # Process key presses
            if key == 27:  # ESC key
                break
            elif key == 13:  # Enter key
                if self.drawing and len(self.current_zone_points) >= 3:
                    # Complete current zone
                    self.zones.append(self.current_zone_points)
                    self.zone_names.append(f"Zone {len(self.zones)}")
                    self.current_zone_points = []
                    self.drawing = False
                    self.selected_zone = len(self.zones) - 1
                    if DEBUG_MODE:
                        print(f"[DEBUG] Zone {len(self.zones)} created")
            elif key == ord('n'):  # Name zone
                if 0 <= self.selected_zone < len(self.zones):
                    cv2.putText(self.frame, "Enter zone name in console", (10, self.frame.shape[0] - 60),
                                cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 0, 255), 2)
                    cv2.imshow("Zone Definition", self.frame)
                    cv2.waitKey(1)

                    name = input(f"Enter name for zone {self.selected_zone + 1}: ")
                    if name:
                        self.zone_names[self.selected_zone] = name
                        if DEBUG_MODE:
                            print(f"[DEBUG] Zone {self.selected_zone + 1} named: {name}")
            elif key == ord('s'):  # Save zones
                self.save_zones()
                # Confirm on screen
                backup_frame = self.frame.copy()
                cv2.putText(self.frame, "Zones Saved!", (self.frame.shape[1] // 2 - 100, self.frame.shape[0] // 2),
                            cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 255, 0), 3)
                cv2.imshow("Zone Definition", self.frame)
                cv2.waitKey(1000)
                self.frame = backup_frame
            elif key == ord('d'):  # Delete zone
                if 0 <= self.selected_zone < len(self.zones):
                    del self.zones[self.selected_zone]
                    if self.selected_zone < len(self.zone_names):
                        del self.zone_names[self.selected_zone]
                    if DEBUG_MODE:
                        print(f"[DEBUG] Zone {self.selected_zone + 1} deleted")
                    self.selected_zone = -1

        # Clean up
        if DEBUG_MODE:
            print("[DEBUG] Cleaning up resources...")
        if self.grabber:
            self.grabber.stop()
        if self.cap:
            self.cap.release()
        cv2.destroyAllWindows()
        return True


if __name__ == "__main__":
    drawer = ZoneDrawer()
    drawer.run()