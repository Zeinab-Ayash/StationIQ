import cv2
import os
import time
import argparse
import numpy as np
import json
import threading
import queue
from ultralytics import YOLO
from collections import defaultdict
from datetime import datetime
import uuid
from dotenv import load_dotenv

# Load camera settings from a local .env file if present (never committed)
load_dotenv()

# Import ByteTrack implementation
from bytetrack import BYTETracker

# Import Database Manager
from data_manager import DataManager

# Camera settings (configured via environment / .env file — see .env.example)
CAMERA_IP = os.environ.get("CAMERA_IP", "127.0.0.1")
CAMERA_PORT = int(os.environ.get("CAMERA_PORT", "554"))
CAMERA_USERNAME = os.environ.get("CAMERA_USERNAME", "admin")
CAMERA_PASSWORD = os.environ.get("CAMERA_PASSWORD", "")

# Get script directory for file paths
SCRIPT_DIR = os.path.dirname(os.path.abspath(__file__))
ZONES_FILE = os.path.join(SCRIPT_DIR, "monitoring_zones.json")

# Target classes from COCO dataset (for display only)
TARGET_CLASSES = [2, 3, 5, 7]

# Class names for display
CLASS_NAMES = {
    0: "Person",
    2: "Car",
    3: "Motorcycle",
    5: "Bus",
    7: "Truck",
    56: "Chair"
}

# Debug flags
DEBUG_MODE = False
FRAME_STATS = True
DETAILED_DEBUG = False


class FrameGrabber:
    """Thread-based frame grabber to reduce latency"""

    def __init__(self, cap):
        self.cap = cap
        self.queue = queue.Queue(maxsize=2)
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
            self.frame_interval = (current_time - self.last_frame_time) * 1000
            self.last_frame_time = current_time

            if not ret:
                if DEBUG_MODE:
                    print("[ERROR] Failed to grab frame")
                time.sleep(0.01)
                continue

            self.frame_count += 1

            if self.queue.full():
                try:
                    self.queue.get_nowait()
                    self.drop_count += 1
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


class VehicleTracker:
    def __init__(self, model_path="../Yolo-Weights/yolo11m.pt", track_buffer=60):  # FIXED MODEL PATH
        """
        Initialize vehicle detector and tracker with database-based statistics
        """
        self.model_path = model_path
        self.zones = []
        self.zone_names = []
        self.cap = None
        self.grabber = None
        self.detector = None
        self.tracker = None
        self.original_width = 0
        self.original_height = 0
        self.track_buffer = track_buffer

        # Initialize database manager
        self.data_manager = DataManager()

        # Generate session ID for this run
        self.session_id = f"session_{int(time.time())}_{uuid.uuid4().hex[:8]}"
        self.data_manager.start_session(self.session_id)
        print(f"[DATABASE] Initialized with session ID: {self.session_id}")

        # Zone tracking with 10-second rule
        self.track_zone_entry_time = {}  # {(track_id, zone_id): entry_time}
        self.track_zone_counted = {}  # {(track_id, zone_id): True/False} - whether we've counted this visit
        self.minimum_zone_time = 10.0  # 10 seconds minimum to count a visit

        # Frame counting for stats
        self.total_frames = 0
        self.detection_stats = {'total': 0, 'target': 0}

        # DETECTION FILTERING
        self.min_detection_confidence = 0.35

        # Database update interval
        self.last_db_stats_update = time.time()
        self.db_stats_update_interval = 2.0  # Update every 2 seconds

        self._setup()

    def _setup(self):
        """Set up the detector, tracker and camera connection"""
        try:
            print(f"Loading YOLOv8 model from {self.model_path}...")
            self.detector = YOLO(self.model_path)
            print("Model loaded successfully")
        except Exception as e:
            print(f"Error loading YOLO model: {e}")
            exit(1)

        # Note: ByteTracker will be initialized after we get camera resolution
        self.tracker = None

        # Register zone cleanup callback will be done after tracker init
        if not self.load_zones():
            print("WARNING: No zones loaded. Vehicle zone monitoring will be disabled.")

        self.connect_to_camera()

    def cleanup_removed_track_from_zones(self, removed_track_id):
        """Clean up when track is removed - log exits if needed"""
        # Check all zones for this track
        zones_to_clean = []
        for (track_id, zone_id), entry_time in list(self.track_zone_entry_time.items()):
            if track_id == removed_track_id:
                zones_to_clean.append((track_id, zone_id))

                # Calculate duration
                duration = time.time() - entry_time

                # Only log exit if this visit was counted (stayed over 10 seconds)
                if (track_id, zone_id) in self.track_zone_counted and self.track_zone_counted[(track_id, zone_id)]:
                    zone_name = self.zone_names[zone_id] if zone_id < len(self.zone_names) else f"Zone {zone_id}"
                    self.data_manager.log_zone_exit(
                        track_id=track_id,
                        zone_id=zone_id,
                        zone_name=zone_name,
                        duration=duration,
                        session_id=self.session_id
                    )

                    if DETAILED_DEBUG:
                        print(f"[CLEANUP] Track {track_id} removed from zone {zone_id} after {duration:.1f}s")

        # Remove from tracking
        for key in zones_to_clean:
            del self.track_zone_entry_time[key]
            if key in self.track_zone_counted:
                del self.track_zone_counted[key]

    def connect_to_camera(self):
        """Connect to the IP camera"""
        if DEBUG_MODE:
            print("[DEBUG] Attempting to connect to camera...")

        simple_url = f"rtsp://{CAMERA_USERNAME}:{CAMERA_PASSWORD}@{CAMERA_IP}:{CAMERA_PORT}/stream1"

        try:
            os.environ[
                "OPENCV_FFMPEG_CAPTURE_OPTIONS"] = "rtsp_transport;tcp|analyzeduration;0|fflags;nobuffer|flags;low_delay"
            self.cap = cv2.VideoCapture(simple_url, cv2.CAP_FFMPEG)
            self.cap.set(cv2.CAP_PROP_FOURCC, cv2.VideoWriter_fourcc(*'H264'))

            if self.cap.isOpened():
                ret, test_frame = self.cap.read()
                if ret and test_frame is not None:
                    self.original_width = int(self.cap.get(cv2.CAP_PROP_FRAME_WIDTH))
                    self.original_height = int(self.cap.get(cv2.CAP_PROP_FRAME_HEIGHT))

                    if DEBUG_MODE:
                        print(f"[DEBUG] Camera connected. Resolution: {self.original_width}x{self.original_height}")

                    # Initialize ByteTracker with LOWERED threshold
                    self.tracker = BYTETracker(
                        track_thresh=0.35,  # LOWERED from 0.5 to 0.35
                        track_buffer=self.track_buffer,
                        match_thresh=0.3,
                        frame_width=self.original_width,
                        frame_height=self.original_height
                    )

                    # Register zone cleanup callback
                    self.tracker.register_track_removal_callback(self.cleanup_removed_track_from_zones)

                    self.grabber = FrameGrabber(self.cap).start()
                    return True
        except Exception as e:
            if DEBUG_MODE:
                print(f"[ERROR] Failed to connect: {str(e)}")

        print("[ERROR] Failed to connect to camera")
        return False

    def load_zones(self):
        """Load previously defined zones"""
        if os.path.exists(ZONES_FILE):
            try:
                with open(ZONES_FILE, 'r') as f:
                    data = json.load(f)
                    self.zones = data.get('zones', [])
                    self.zone_names = data.get('names', [])
                    print(f"Loaded {len(self.zones)} zones from {ZONES_FILE}")
                    return True
            except Exception as e:
                print(f"Error loading zones: {e}")
                return False
        else:
            print(f"Zones file not found: {ZONES_FILE}")
            return False

    def point_in_polygon(self, point, polygon):
        """Check if a point is inside a polygon using ray casting algorithm"""
        x, y = point
        n = len(polygon)
        inside = False

        p1x, p1y = polygon[0]
        for i in range(1, n + 1):
            p2x, p2y = polygon[i % n]
            if y > min(p1y, p2y) and y <= max(p1y, p2y) and x <= max(p1x, p2x):
                if p1y != p2y:
                    xinters = (y - p1y) * (p2x - p1x) / (p2y - p1y) + p1x
                if p1x == p2x or x <= xinters:
                    inside = not inside
            p1x, p1y = p2x, p2y

        return inside

    def check_track_in_zones(self, track):
        """Check if track is in any zone and update database accordingly"""
        bbox = track.get_bbox()
        x1, y1, x2, y2 = bbox
        point = [(x1 + x2) / 2, (y1 + y2) / 2]

        track_id = track.track_id
        current_time = time.time()

        # Check all zones
        currently_in_zones = set()

        for zone_id, zone in enumerate(self.zones):
            if self.point_in_polygon(point, zone):
                currently_in_zones.add(zone_id)

                # Check if this is a new entry
                key = (track_id, zone_id)
                if key not in self.track_zone_entry_time:
                    # New entry to zone - start timer but don't count yet
                    self.track_zone_entry_time[key] = current_time
                    self.track_zone_counted[key] = False

                    if DETAILED_DEBUG:
                        class_name = CLASS_NAMES.get(track.class_id, "Unknown")
                        zone_name = self.zone_names[zone_id] if zone_id < len(self.zone_names) else f"Zone {zone_id}"
                        print(f"[ZONE-TIMER] {class_name} ID:{track_id} entered {zone_name} - Timer started")

                else:
                    # Already in zone - check if we should count it
                    time_in_zone = current_time - self.track_zone_entry_time[key]

                    # If stayed over 10 seconds and not counted yet, count it now
                    if time_in_zone >= self.minimum_zone_time and not self.track_zone_counted[key]:
                        self.track_zone_counted[key] = True

                        # Log to database
                        class_name = CLASS_NAMES.get(track.class_id, "Unknown")
                        zone_name = self.zone_names[zone_id] if zone_id < len(self.zone_names) else f"Zone {zone_id}"

                        self.data_manager.log_zone_entry(
                            track_id=track_id,
                            zone_id=zone_id,
                            zone_name=zone_name,
                            object_type=class_name,
                            session_id=self.session_id
                        )

                        print(
                            f"[ZONE-COUNTED] {class_name} ID:{track_id} counted in {zone_name} after {self.minimum_zone_time}s")

        # Check for exits
        keys_to_remove = []
        for key in list(self.track_zone_entry_time.keys()):
            track_id_key, zone_id_key = key
            if track_id_key == track_id and zone_id_key not in currently_in_zones:
                # Track has left this zone
                entry_time = self.track_zone_entry_time[key]
                duration = current_time - entry_time
                keys_to_remove.append(key)

                # Only log exit if this visit was counted
                if key in self.track_zone_counted and self.track_zone_counted[key]:
                    zone_name = self.zone_names[zone_id_key] if zone_id_key < len(
                        self.zone_names) else f"Zone {zone_id_key}"

                    self.data_manager.log_zone_exit(
                        track_id=track_id,
                        zone_id=zone_id_key,
                        zone_name=zone_name,
                        duration=duration,
                        session_id=self.session_id
                    )

                    class_name = CLASS_NAMES.get(track.class_id, "Unknown")
                    print(
                        f"[ZONE-EXIT] {class_name} ID:{track_id} left {zone_name} after {duration:.1f}s (was counted)")
                else:
                    if DETAILED_DEBUG:
                        class_name = CLASS_NAMES.get(track.class_id, "Unknown")
                        zone_name = self.zone_names[zone_id_key] if zone_id_key < len(
                            self.zone_names) else f"Zone {zone_id_key}"
                        print(
                            f"[ZONE-SKIP] {class_name} ID:{track_id} left {zone_name} after {duration:.1f}s (NOT counted - under {self.minimum_zone_time}s)")

        # Remove exited zones from tracking
        for key in keys_to_remove:
            del self.track_zone_entry_time[key]
            if key in self.track_zone_counted:
                del self.track_zone_counted[key]

        # Return zone info for display
        if currently_in_zones:
            zone_id = list(currently_in_zones)[0]  # Use first zone if in multiple
            if (track_id, zone_id) in self.track_zone_entry_time:
                duration = current_time - self.track_zone_entry_time[(track_id, zone_id)]
                is_counted = self.track_zone_counted.get((track_id, zone_id), False)
                return True, zone_id, duration, is_counted

        return False, None, 0, False

    def get_zone_stats_from_db(self):
        """Get current zone statistics from database"""
        # Get current visitors
        current_visitors = {}
        for row in self.data_manager.get_current_visitors_in_zones():
            current_visitors[row['zone_id']] = {
                'current_count': row['current_count'],
                'visitors': row['visitors']
            }

        # Get today's totals
        totals = {}
        for row in self.data_manager.get_zone_totals_today():
            totals[row['zone_id']] = {
                'total_visitors': row['total_visitors'],
                'current_visitors': row['current_visitors'],
                'avg_duration': row['avg_duration'] if row['avg_duration'] else 0
            }

        # Combine into zone stats
        zone_stats = {}
        for i, zone_name in enumerate(self.zone_names):
            zone_stats[i] = {
                'name': zone_name,
                'current_count': current_visitors.get(i, {}).get('current_count', 0),
                'total_count': totals.get(i, {}).get('total_visitors', 0),
                'avg_duration': totals.get(i, {}).get('avg_duration', 0)
            }

        return zone_stats

    def draw_zones(self, frame):
        """Draw all zones on the frame with database-based stats"""
        zone_stats = self.get_zone_stats_from_db()

        for i, zone in enumerate(self.zones):
            zone_array = np.array(zone, np.int32).reshape((-1, 1, 2))
            cv2.polylines(frame, [zone_array], True, (0, 255, 0), 2)

            if i in zone_stats:
                stats = zone_stats[i]
                zone_text = f"{stats['name']} (Now: {stats['current_count']}, Total: {stats['total_count']})"

                # Add average duration if available
                if stats['avg_duration'] > 0:
                    zone_text += f" Avg: {stats['avg_duration']:.1f}s"

                cv2.putText(frame, zone_text, (zone[0][0], zone[0][1] - 10),
                            cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 0), 2)

        return frame

    def run(self):
        """Main loop with database-based tracking"""
        global DETAILED_DEBUG

        cv2.namedWindow("Vehicle Tracking - Database Edition", cv2.WINDOW_NORMAL)

        frame_count = 0
        start_time = time.time()
        fps = 0
        last_stats_time = time.time()

        print("Starting database-based vehicle tracking...")
        print("[DATABASE] All zone statistics are now calculated from the database")
        print("[DETECTION] Fixed to match ip_test.py detection performance")
        print("[INFO] Press 'q' to quit, 'd' for debug, 'e' to export Excel, 'i' for database info")

        while True:
            ret, frame = self.grabber.read()
            if not ret:
                print("[ERROR] Failed to get frame, retrying...")
                time.sleep(0.1)
                continue

            frame_process_start = time.time()
            self.total_frames += 1

            # SIMPLIFIED YOLO Detection - EXACTLY like ip_test.py
            results = self.detector(frame, stream=True)

            # Extract detections with SIMPLE filtering like ip_test.py
            detections = []

            for result in results:
                boxes = result.boxes.cpu().numpy()
                for box in boxes:
                    try:
                        x1, y1, x2, y2 = box.xyxy[0].astype(int)
                        conf = float(box.conf[0])
                        class_id = int(box.cls[0])

                        # Get class name
                        class_name = self.detector.names[class_id]

                        # SIMPLE filtering like ip_test.py - just class name and confidence
                        if (class_name == 'car' or class_name == 'bus' or class_name == 'truck' or class_name == 'motorcycle') and conf > 0.35:
                            # DRAW WHITE DETECTION BOXES like ip_test.py - FIXED CONFIDENCE FORMAT
                            cv2.putText(frame, f'{class_name} {conf:.2f}', (x1, y1 - 10), cv2.FONT_HERSHEY_SIMPLEX, 0.7,
                                        (0, 150, 0), 2)
                            cv2.rectangle(frame, (x1, y1), (x2, y2), (255, 255, 255), 2)

                            detections.append([x1, y1, x2, y2, conf, class_id])
                            self.detection_stats['total'] += 1
                            if class_id in TARGET_CLASSES:
                                self.detection_stats['target'] += 1

                    except Exception as e:
                        if DETAILED_DEBUG:
                            print(f"[ERROR] Error processing detection: {e}")

            # Update tracker
            tracks = self.tracker.update(detections)

            # DON'T filter tracks for display - show ALL tracks
            display_tracks = tracks

            # Check zones for each track
            track_zone_info = {}
            for track in display_tracks:
                is_in_zone, zone_id, duration, is_counted = self.check_track_in_zones(track)
                track_zone_info[track.track_id] = (is_in_zone, zone_id, duration, is_counted)

            # Draw zones and tracks
            frame = self.draw_zones(frame)
            frame = self.draw_tracks_with_zone_info(frame, display_tracks, track_zone_info)

            # Calculate FPS
            frame_count += 1
            current_time = time.time()
            elapsed_time = current_time - start_time

            if elapsed_time >= 1.0:
                fps = frame_count / elapsed_time
                frame_count = 0
                start_time = current_time

            process_time = (time.time() - frame_process_start) * 1000

            # Display stats
            cv2.putText(frame, f"FPS: {fps:.1f}, Process: {process_time:.1f}ms",
                        (10, 40), cv2.FONT_HERSHEY_SIMPLEX, 1.4, (0, 255, 0), 3)
            cv2.putText(frame, f"Tracked: {len(display_tracks)} | Detections: {len(detections)}",
                        (10, 80), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 255, 0), 3)
            cv2.putText(frame, f"Session: {self.session_id[-8:]}",
                        (10, 120), cv2.FONT_HERSHEY_SIMPLEX, 1.0, (0, 255, 0), 2)

            # Get total visitors in zones from database
            zone_stats = self.get_zone_stats_from_db()
            total_current = sum(stats['current_count'] for stats in zone_stats.values())
            total_all_time = sum(stats['total_count'] for stats in zone_stats.values())

            cv2.putText(frame, f"In Zones Now: {total_current} (Total Today: {total_all_time})",
                        (10, 160), cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 255, 0), 3)

            # Print periodic stats
            if FRAME_STATS and (current_time - last_stats_time) > 10.0:
                stats = self.grabber.get_stats()

                print(f"\n[STATS] FPS: {fps:.1f} | Detections: {len(detections)} | Session: {self.session_id[-8:]}")
                print("[ZONE STATS FROM DATABASE]")
                for zone_id, stats in zone_stats.items():
                    print(f"  {stats['name']}: Current={stats['current_count']}, "
                          f"Total={stats['total_count']}, Avg={stats['avg_duration']:.1f}s")

                last_stats_time = current_time

            # Display instructions
            cv2.putText(frame, "Press 'q' to quit, 'd' for debug, 'e' to export Excel, 'i' for DB info",
                        (frame.shape[1] - 600, 30), cv2.FONT_HERSHEY_SIMPLEX, 0.7, (0, 255, 255), 2)

            # Show frame
            cv2.imshow("Vehicle Tracking - Database Edition", frame)

            # ADD WINDOW RESIZING like ip_test.py
            frame_height, frame_width = frame.shape[:2]

            # Handle key presses
            key = cv2.waitKey(1) & 0xFF
            if key == ord('q') or key == 27:
                break
            elif key == ord('d'):
                DETAILED_DEBUG = not DETAILED_DEBUG
                print(f"[INFO] Detailed debug: {'ON' if DETAILED_DEBUG else 'OFF'}")
            elif key == ord('e'):  # Export to Excel
                output_file = f"tracking_report_{datetime.now().strftime('%Y%m%d_%H%M%S')}.xlsx"
                self.data_manager.export_to_excel(output_file)
                print(f"[EXPORT] Report saved to {output_file}")
                # Show confirmation on screen
                cv2.putText(frame, "Report Exported!",
                            (frame.shape[1] // 2 - 100, frame.shape[0] // 2),
                            cv2.FONT_HERSHEY_SIMPLEX, 1.2, (0, 255, 0), 3)
                cv2.imshow("Vehicle Tracking - Database Edition", frame)
                cv2.waitKey(2000)
            elif key == ord('i'):  # Database info
                print("\n[DATABASE INFO]")
                info = self.data_manager.get_database_info()
                for table, details in info.items():
                    print(f"  Table: {table}")
                    print(f"    Records: {details['record_count']}")
                    print(f"    Columns: {', '.join(details['columns'])}")
                print()

        # Cleanup
        print("\nShutting down...")

        # End session
        self.data_manager.end_session(self.session_id)

        # Print final session statistics
        print("\n[FINAL SESSION SUMMARY]")
        print(f"Session ID: {self.session_id}")

        # Get final stats from database
        zone_stats = self.get_zone_stats_from_db()
        for zone_id, stats in zone_stats.items():
            print(f"  {stats['name']}: Total={stats['total_count']}, "
                  f"Avg Duration={stats['avg_duration']:.1f}s")

        if self.grabber:
            self.grabber.stop()
        if self.cap:
            self.cap.release()
        cv2.destroyAllWindows()

    def draw_tracks_with_zone_info(self, frame, tracks, track_zone_info):
        """Draw tracks using pre-calculated zone information"""
        for track in tracks:
            bbox = track.get_bbox()
            x1, y1, x2, y2 = [int(p) for p in bbox]

            track_id = track.track_id
            class_id = track.class_id
            confidence = track.confidence
            class_name = CLASS_NAMES.get(class_id, "Unknown")

            # Get zone info
            is_in_zone, zone_id, duration, is_counted = track_zone_info.get(track_id, (False, None, 0, False))

            # Determine color based on zone status and timing
            if not is_in_zone:
                color = (0, 0, 255)  # Red - outside zone
            elif is_in_zone and not is_counted:
                # Orange - in zone but not counted yet (under 10 seconds)
                color = (0, 165, 255)  # Orange in BGR
            else:
                # Green - in zone and counted
                color = (0, 255, 0)

            # Line thickness
            track_age = getattr(track, 'hits', 1)
            thickness = min(4, max(2, track_age // 3))

            # Draw bounding box with appropriate color
            cv2.rectangle(frame, (x1, y1), (x2, y2), color, thickness)

            # Draw center point
            center = (int((x1 + x2) / 2), int((y1 + y2) / 2))
            cv2.circle(frame, center, 5, (255, 255, 0), -1)

            # Draw trajectory
            if hasattr(track, 'trajectory') and len(track.trajectory) > 2:
                points = list(track.trajectory)
                for i in range(len(points) - 1):
                    p1 = (int(points[i][0]), int(points[i][1]))
                    p2 = (int(points[i + 1][0]), int(points[i + 1][1]))
                    alpha = (i + 1) / len(points)
                    trail_color = tuple(int(c * alpha) for c in color)
                    cv2.line(frame, p1, p2, trail_color, 2)

            # Zone info
            in_zone_info = ""
            if is_in_zone and zone_id is not None:
                zone_name = self.zone_names[zone_id] if zone_id < len(self.zone_names) else f"Zone {zone_id}"
                if is_counted:
                    in_zone_info = f" | {zone_name}: {duration:.1f}s"
                else:
                    # Show countdown to 10 seconds
                    remaining = self.minimum_zone_time - duration
                    in_zone_info = f" | {zone_name}: {remaining:.1f}s to count"

            # Enhanced label with bigger font
            label = f"{class_name} #{track_id}{in_zone_info}"

            # Background for text - make it bigger
            label_font_scale = 0.8
            thickness = 2
            (label_width, label_height), baseline = cv2.getTextSize(
                label, cv2.FONT_HERSHEY_SIMPLEX, label_font_scale, thickness)

            bg_rect_x1 = x1 - 5
            bg_rect_y1 = y1 - label_height - 15
            bg_rect_x2 = x1 + label_width + 10
            bg_rect_y2 = y1 + 5

            cv2.rectangle(frame, (bg_rect_x1, bg_rect_y1),
                          (bg_rect_x2, bg_rect_y2), (0, 0, 0), -1)

            text_draw_x = x1
            text_draw_y = y1 - 5

            cv2.putText(frame, label, (text_draw_x, text_draw_y),
                        cv2.FONT_HERSHEY_SIMPLEX, label_font_scale, (255, 255, 255), thickness,
                        cv2.LINE_AA)

        return frame


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="FINAL FIXED Database-based Vehicle Detection and Tracking System")
    parser.add_argument("--model", type=str, default="../Yolo-Weights/yolo11m.pt",
                        help="Path to YOLOv8 model file")
    parser.add_argument("--buffer", type=int, default=60,
                        help="Track buffer: how many frames to keep lost tracks")
    args = parser.parse_args()

    print("=" * 60)
    print("FINAL FIXED DATABASE-BASED VEHICLE TRACKER")
    print("=" * 60)
    print("✅ All fixes applied:")
    print("✅ Confidence format fixed (shows x.xx instead of many decimals)")
    print("✅ Model path consistency fixed")
    print("✅ Time displays properly formatted")
    print("✅ Detection visualization working")
    print("✅ Zone monitoring with 10-second rule")
    print("✅ Database integration complete")
    print("=" * 60)

    # Create and run tracker
    tracker = VehicleTracker(model_path=args.model, track_buffer=args.buffer)
    tracker.run()