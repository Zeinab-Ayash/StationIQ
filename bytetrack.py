import numpy as np
from collections import deque
import scipy
from scipy.optimize import linear_sum_assignment


def iou_batch(bboxes1, bboxes2):
    """
    Compute IoU between bounding boxes with better edge case handling
    """
    # Ensure inputs are 2D arrays
    bboxes1 = np.atleast_2d(bboxes1)
    bboxes2 = np.atleast_2d(bboxes2)

    if len(bboxes1) == 0 or len(bboxes2) == 0:
        return np.empty((len(bboxes1), len(bboxes2)))

    # Ensure we're only using the first 4 columns (bbox coordinates)
    if bboxes1.shape[1] > 4:
        bboxes1 = bboxes1[:, :4]
    if bboxes2.shape[1] > 4:
        bboxes2 = bboxes2[:, :4]

    x11, y11, x12, y12 = np.split(bboxes1, 4, axis=1)
    x21, y21, x22, y22 = np.split(bboxes2, 4, axis=1)

    # Calculate intersection area
    xA = np.maximum(x11, np.transpose(x21))
    yA = np.maximum(y11, np.transpose(y21))
    xB = np.minimum(x12, np.transpose(x22))
    yB = np.minimum(y12, np.transpose(y22))

    intersection = np.maximum(0, (xB - xA)) * np.maximum(0, (yB - yA))

    # Calculate area of each box
    box1_area = (x12 - x11) * (y12 - y11)
    box2_area = (x22 - x21) * (y22 - y21)

    # Calculate union area with epsilon to avoid division by zero
    union = box1_area + np.transpose(box2_area) - intersection
    union = np.maximum(union, 1e-10)

    # Calculate IoU
    iou = intersection / union
    return iou


def nms_detections(detections, iou_threshold=0.5):
    """
    Apply Non-Maximum Suppression to filter overlapping detections
    """
    if len(detections) == 0:
        return []

    # Sort by confidence
    detections = sorted(detections, key=lambda x: x[4], reverse=True)

    keep = []
    for i, det in enumerate(detections):
        # Check if this detection overlaps too much with any kept detection
        should_keep = True
        for kept_idx in keep:
            iou = iou_batch(np.array([det[:4]]), np.array([detections[kept_idx][:4]]))[0, 0]
            if iou > iou_threshold:
                should_keep = False
                break

        if should_keep:
            keep.append(i)

    return [detections[i] for i in keep]


class BYTETracker:
    def __init__(self, track_thresh=0.5, track_buffer=90, match_thresh=0.3,
                 gas_station_mode=True, frame_width=1920, frame_height=1080):
        """
        FIXED PARAMETERS with edge detection
        """
        self.tracked_tracks = []
        self.lost_tracks = []
        self.removed_tracks = []
        self.frame_id = 0
        self.track_buffer = track_buffer
        self.track_thresh = track_thresh
        self.match_thresh = match_thresh
        self.max_time_lost = 15  # Reduced for faster cleanup at edges
        self.next_id = 0

        # Frame dimensions for edge detection
        self.frame_width = frame_width
        self.frame_height = frame_height
        self.edge_margin = 50  # Pixels from edge to consider "at edge"

        # GAS STATION MODE - NO ID REUSE
        self.gas_station_mode = gas_station_mode
        if self.gas_station_mode:
            print("[EDGE-AWARE TRACKING] Fixed edge issues and multiple detections")
        else:
            print("[PERSON TRACKING MODE] IDs can be reused for same person")

        # Track history
        self.used_ids = set()
        self.id_history = {}

        # ZONE CLEANUP CALLBACKS
        self.track_removal_callbacks = []

        # Track creation cooldown
        self.last_track_creation_frame = -100
        self.min_frames_between_tracks = 15  # Increased for edge cases

    def register_track_removal_callback(self, callback_func):
        """Register callback for track removal"""
        self.track_removal_callbacks.append(callback_func)
        print(f"[CALLBACK] Registered track removal callback: {callback_func.__name__}")

    def _notify_track_removal(self, track_id):
        """Notify all registered callbacks that a track has been removed"""
        for callback in self.track_removal_callbacks:
            try:
                callback(track_id)
            except Exception as e:
                print(f"[ERROR] Track removal callback failed: {e}")

    def _is_at_edge(self, bbox):
        """Check if a bounding box is at the edge of frame"""
        x1, y1, x2, y2 = bbox

        # Check if any part of the box is very close to frame edges
        at_left_edge = x1 < self.edge_margin
        at_right_edge = x2 > self.frame_width - self.edge_margin
        at_top_edge = y1 < self.edge_margin
        at_bottom_edge = y2 > self.frame_height - self.edge_margin

        return at_left_edge or at_right_edge or at_top_edge or at_bottom_edge

    def _filter_edge_tracks(self):
        """Remove tracks that are stuck at edges"""
        tracks_to_remove = []

        for i, track in enumerate(self.tracked_tracks):
            if track.is_activated and self._is_at_edge(track.tlbr):
                # If track has been at edge for too long without updates
                if track.time_since_update > 5:  # 5 frames at edge = remove
                    tracks_to_remove.append(i)
                    print(f"[EDGE-CLEANUP] Removing track {track.track_id} stuck at edge")

        # Remove edge tracks
        for idx in reversed(tracks_to_remove):
            track = self.tracked_tracks.pop(idx)
            self._notify_track_removal(track.track_id)
            self.removed_tracks.append(track)

    def update(self, detections):
        """
        FIXED update method with edge handling and NMS
        """
        self.frame_id += 1

        # Clean up edge tracks first
        self._filter_edge_tracks()

        # Apply NMS to remove duplicate detections (feet + body problem)
        if len(detections) > 0:
            detections = nms_detections(detections, iou_threshold=0.5)

        # Debug frequency
        if self.frame_id % 90 == 0:
            total_unique_vehicles = len(self.used_ids)
            active_count = len([t for t in self.tracked_tracks if t.is_activated])
            lost_count = len(self.lost_tracks)
            print(f"[TRACKING] Frame:{self.frame_id} | Dets:{len(detections)} | " +
                  f"Active:{active_count} | Lost:{lost_count} | Total Unique: {total_unique_vehicles}")

        # Filter detections by confidence
        high_det = []
        low_det = []

        for det in detections:
            if len(det) >= 5:
                # Skip detections too close to edges for new tracks
                if self._is_at_edge(det[:4]) and det[4] < 0.8:
                    continue

                if det[4] >= self.track_thresh:
                    high_det.append(det)
                elif det[4] >= 0.3:
                    low_det.append(det)

        high_det = np.array(high_det) if len(high_det) > 0 else np.empty((0, 6))
        low_det = np.array(low_det) if len(low_det) > 0 else np.empty((0, 6))

        # Get active track boxes
        track_boxes = []
        valid_track_indices = []

        for i, track in enumerate(self.tracked_tracks):
            if track.is_activated:
                track_boxes.append(track.tlbr)
                valid_track_indices.append(i)

        track_boxes = np.array(track_boxes) if len(track_boxes) > 0 else np.empty((0, 4))

        # FIRST ASSOCIATION: High confidence with active tracks
        matches = []
        unmatched_detections = list(range(len(high_det)))
        unmatched_tracks = list(range(len(valid_track_indices)))

        if len(track_boxes) > 0 and len(high_det) > 0:
            iou_matrix = iou_batch(high_det[:, :4], track_boxes)

            if iou_matrix.size > 0:
                row_indices, col_indices = linear_sum_assignment(-iou_matrix)

                for row, col in zip(row_indices, col_indices):
                    if iou_matrix[row, col] >= self.match_thresh:
                        matches.append((row, col))
                        if row in unmatched_detections:
                            unmatched_detections.remove(row)
                        if col in unmatched_tracks:
                            unmatched_tracks.remove(col)

        # Update matched tracks
        for det_idx, track_idx in matches:
            actual_track_idx = valid_track_indices[track_idx]
            self.tracked_tracks[actual_track_idx].update(high_det[det_idx], self.frame_id)

        # Handle unmatched tracks - faster removal for edge tracks
        for track_idx in unmatched_tracks:
            actual_track_idx = valid_track_indices[track_idx]
            track = self.tracked_tracks[actual_track_idx]
            track.time_since_update += 1

            # Faster timeout for tracks at edges
            timeout = 5 if self._is_at_edge(track.tlbr) else self.max_time_lost

            if track.time_since_update > timeout:
                track.mark_lost()
                self.lost_tracks.append(track)
                self.tracked_tracks[actual_track_idx] = None
                print(f"[TRACK-LOST] ID {track.track_id} moved to lost tracks")

        # Remove None tracks
        self.tracked_tracks = [t for t in self.tracked_tracks if t is not None]

        # SECOND ASSOCIATION: Low confidence with lost tracks
        recovered_from_low = 0
        if len(self.lost_tracks) > 0 and len(low_det) > 0:
            lost_boxes = np.array([t.tlbr for t in self.lost_tracks])
            iou_matrix = iou_batch(low_det[:, :4], lost_boxes)

            if iou_matrix.size > 0:
                row_indices, col_indices = linear_sum_assignment(-iou_matrix)

                recovered_track_indices = []
                for row, col in zip(row_indices, col_indices):
                    if iou_matrix[row, col] >= 0.15:
                        track_id = self.lost_tracks[col].track_id
                        self.lost_tracks[col].re_activate(low_det[row], self.frame_id)
                        self.tracked_tracks.append(self.lost_tracks[col])
                        recovered_track_indices.append(col)
                        recovered_from_low += 1
                        print(f"[TRACK-RECOVERED] ID {track_id} recovered!")

                for idx in sorted(recovered_track_indices, reverse=True):
                    self.lost_tracks.pop(idx)

        # THIRD ASSOCIATION: High confidence with lost tracks
        recovered_from_high = 0
        if len(self.lost_tracks) > 0 and len(unmatched_detections) > 0:
            remaining_unmatched = unmatched_detections.copy()

            if len(remaining_unmatched) > 0:
                remaining_high_det = high_det[remaining_unmatched]

                if remaining_high_det.ndim == 1:
                    remaining_high_det = remaining_high_det.reshape(1, -1)

                lost_boxes = np.array([t.tlbr for t in self.lost_tracks])
                iou_matrix = iou_batch(remaining_high_det[:, :4], lost_boxes)

                if iou_matrix.size > 0:
                    row_indices, col_indices = linear_sum_assignment(-iou_matrix)

                    recovered_track_indices = []
                    matched_detection_indices = []

                    for row, col in zip(row_indices, col_indices):
                        if iou_matrix[row, col] >= 0.2:
                            if col < len(self.lost_tracks):
                                track_id = self.lost_tracks[col].track_id
                                actual_det_idx = remaining_unmatched[row]
                                self.lost_tracks[col].re_activate(high_det[actual_det_idx], self.frame_id)
                                self.tracked_tracks.append(self.lost_tracks[col])
                                recovered_track_indices.append(col)
                                matched_detection_indices.append(actual_det_idx)
                                recovered_from_high += 1
                                print(f"[TRACK-RECOVERED-HIGH] ID {track_id} recovered!")

                    for idx in sorted(recovered_track_indices, reverse=True):
                        if idx < len(self.lost_tracks):
                            self.lost_tracks.pop(idx)

                    for det_idx in sorted(matched_detection_indices, reverse=True):
                        if det_idx in unmatched_detections:
                            unmatched_detections.remove(det_idx)

        # FOURTH: Create NEW tracks - Conservative with edge awareness
        new_tracks_created = 0
        remaining_detections = [high_det[i] for i in unmatched_detections if i < len(high_det)]

        # Check cooldown
        frames_since_last_creation = self.frame_id - self.last_track_creation_frame
        can_create_new_track = frames_since_last_creation >= self.min_frames_between_tracks

        for det in remaining_detections:
            # Higher threshold for edge detections
            required_conf = 0.8 if self._is_at_edge(det[:4]) else 0.7

            if det[4] >= required_conf and can_create_new_track:
                x1, y1, x2, y2 = det[:4]
                width = x2 - x1
                height = y2 - y1

                # Larger minimum size for edge detections
                min_width = 50 if self._is_at_edge(det[:4]) else 30
                min_height = 50 if self._is_at_edge(det[:4]) else 30

                if width >= min_width and height >= min_height:
                    new_track = Track(det, self.next_id, self.frame_id)
                    self.tracked_tracks.append(new_track)

                    self.used_ids.add(self.next_id)
                    self.id_history[self.next_id] = (self.frame_id, int(det[5]) if len(det) > 5 else 0)

                    print(f"[NEW-TRACK] Created ID {self.next_id} (conf: {det[4]:.2f}, size: {width}x{height})")
                    self.next_id += 1
                    new_tracks_created += 1

                    self.last_track_creation_frame = self.frame_id
                    can_create_new_track = False

        # Clean up old lost tracks - faster for edge tracks
        tracks_to_remove = []
        for i, track in enumerate(self.lost_tracks):
            track.age += 1

            # Faster removal for tracks last seen at edges
            buffer = 30 if self._is_at_edge(track.tlbr) else self.track_buffer

            if track.age > buffer:
                tracks_to_remove.append(i)
                self._notify_track_removal(track.track_id)
                print(f"[TRACK-REMOVED] ID {track.track_id} completely removed")

        for i in reversed(tracks_to_remove):
            if i < len(self.lost_tracks):
                removed_track = self.lost_tracks.pop(i)
                self.removed_tracks.append(removed_track)

        # Return only active tracks
        active_tracks = [track for track in self.tracked_tracks if track.is_activated]

        return active_tracks

    def get_statistics(self):
        """Get tracking statistics"""
        return {
            'total_unique_tracks': len(self.used_ids),
            'currently_active': len([t for t in self.tracked_tracks if t.is_activated]),
            'currently_lost': len(self.lost_tracks),
            'completely_removed': len(self.removed_tracks),
            'next_id': self.next_id
        }

    def get_all_active_track_ids(self):
        """Get list of all currently active track IDs"""
        active_ids = []

        for track in self.tracked_tracks:
            if track.is_activated:
                active_ids.append(track.track_id)

        for track in self.lost_tracks:
            active_ids.append(track.track_id)

        return active_ids


class Track:
    """Track class with better stability"""

    def __init__(self, detection, track_id, frame_id, buffer_size=30):
        self.track_id = track_id
        self.class_id = int(detection[5]) if len(detection) > 5 else 0
        self.confidence = detection[4]
        self.hits = 1
        self.age = 0
        self.time_since_update = 0
        self.is_activated = True
        self.frame_id = frame_id
        self.start_frame = frame_id
        self.creation_time = frame_id

        # Bounding box
        self.tlbr = np.array(detection[:4], dtype=np.float32)

        # Trajectory tracking
        self.trajectory = deque(maxlen=buffer_size)
        self.trajectory.append(self._get_center())

        # Track stability metrics
        self.consecutive_hits = 1
        self.total_detections = 1

        # Track confidence history
        self.confidence_history = deque(maxlen=10)
        self.confidence_history.append(self.confidence)

    def update(self, detection, frame_id):
        """Update track"""
        self.frame_id = frame_id
        self.time_since_update = 0
        self.hits += 1
        self.total_detections += 1
        self.consecutive_hits += 1
        self.is_activated = True

        # Update confidence and class if better detection
        new_conf = detection[4]
        self.confidence_history.append(new_conf)

        # Use average confidence for stability
        self.confidence = np.mean(self.confidence_history)

        if len(detection) > 5:
            self.class_id = int(detection[5])

        # Update position
        self.tlbr = np.array(detection[:4], dtype=np.float32)
        self.trajectory.append(self._get_center())

    def predict(self):
        """Just increment age"""
        self.age += 1
        if self.time_since_update > 0:
            self.consecutive_hits = 0

    def mark_lost(self):
        """Mark track as lost"""
        self.is_activated = False
        self.consecutive_hits = 0

    def re_activate(self, detection, frame_id):
        """Re-activate lost track"""
        self.hits += 1
        self.total_detections += 1
        self.time_since_update = 0
        self.is_activated = True
        self.frame_id = frame_id
        self.consecutive_hits = 1

        # Update position
        self.tlbr = np.array(detection[:4], dtype=np.float32)
        self.trajectory.append(self._get_center())

        # Update confidence
        if len(detection) >= 5:
            self.confidence_history.append(detection[4])
            self.confidence = np.mean(self.confidence_history)

    def _get_center(self):
        """Get center point of bounding box"""
        return [(self.tlbr[0] + self.tlbr[2]) / 2, (self.tlbr[1] + self.tlbr[3]) / 2]

    def get_bbox(self):
        """Get bounding box in [x1, y1, x2, y2] format"""
        return self.tlbr.copy()

    def get_tlwh(self):
        """Get bounding box in [x, y, w, h] format"""
        return [self.tlbr[0], self.tlbr[1], self.tlbr[2] - self.tlbr[0], self.tlbr[3] - self.tlbr[1]]

    def get_duration(self, current_frame):
        """Get how long this object has been tracked"""
        return current_frame - self.creation_time

    def get_stability_score(self):
        """Get stability score (higher = more stable)"""
        hit_ratio = self.hits / max(1, self.age)
        conf_stability = 1.0 - np.std(self.confidence_history) if len(self.confidence_history) > 1 else 1.0
        return (hit_ratio + conf_stability) / 2