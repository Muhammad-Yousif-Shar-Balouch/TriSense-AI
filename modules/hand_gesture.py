import time
import urllib.request
from collections import deque
from pathlib import Path
from typing import Any
import numpy as np

from modules.storage import MODEL_DIR


HAND_MODEL_URL = (
    "https://storage.googleapis.com/mediapipe-models/hand_landmarker/"
    "hand_landmarker/float16/1/hand_landmarker.task"
)
HAND_MODEL_PATH = MODEL_DIR / "hand_landmarker.task"


GESTURE_ACTIONS = {
    "open_palm": ("Open palm", "start"),
    "thumbs_up": ("Thumbs up", "start"),
    "closed_fist": ("Closed fist", "pause"),
    "victory_sign": ("V sign", "next"),
    "index_point": ("Index point", "previous"),
}
SRS_GESTURES = {
    "thumbs_up": ("Thumbs up", "start"),
    "thumbs_down": ("Thumbs down", "end"),
    "closed_fist": ("Closed fist", "pause"),
    "open_palm": ("Open palm", "resume"),
    "index_point": ("Index finger up", "next"),
    "victory_sign": ("Two fingers up", "previous"),
    "pinch": ("Pinch", "zoom_in"),
    "three_fingers": ("Three fingers up", "zoom_out"),
}
HAND_CONNECTIONS = (
    (0, 1), (1, 2), (2, 3), (3, 4), (0, 5), (5, 6), (6, 7), (7, 8),
    (5, 9), (9, 10), (10, 11), (11, 12), (9, 13), (13, 14), (14, 15), (15, 16),
    (13, 17), (17, 18), (18, 19), (19, 20), (0, 17),
)


def classify_hand_landmarks(landmarks: Any, *, srs: bool = False) -> str | None:
    """Classify presentation gestures from hand landmarks."""
    wrist = np.array([landmarks[0].x, landmarks[0].y], dtype=np.float32)
    finger_states: list[str] = []
    for tip, pip in ((8, 6), (12, 10), (16, 14), (20, 18)):
        tip_point = np.array(
            [landmarks[tip].x, landmarks[tip].y], dtype=np.float32
        )
        pip_point = np.array(
            [landmarks[pip].x, landmarks[pip].y], dtype=np.float32
        )
        tip_distance = float(np.linalg.norm(tip_point - wrist))
        pip_distance = float(np.linalg.norm(pip_point - wrist))
        if tip_distance > pip_distance * 1.12:
            finger_states.append("extended")
        elif tip_distance < pip_distance * 0.88:
            finger_states.append("folded")
        else:
            finger_states.append("uncertain")

    if srs:
        palm = float(np.hypot(landmarks[9].x - wrist[0], landmarks[9].y - wrist[1]))
        if palm > 0.02 and finger_states[1:] == ["folded"] * 3 and np.hypot(
                landmarks[4].x - landmarks[8].x, landmarks[4].y - landmarks[8].y) < palm * 0.18:
            return "pinch"
        if finger_states == ["extended"] * 3 + ["folded"]:
            return "three_fingers"
    if finger_states == ["extended"] * 4:
        return "open_palm"
    if finger_states == ["folded"] * 4:
        thumb_tip, thumb_joint = landmarks[4], landmarks[3]
        knuckles = [landmarks[index].y for index in (5, 9, 13, 17)]
        palm_height = abs(float(wrist[1]) - sum(knuckles) / len(knuckles))
        # Require the thumb to extend above every knuckle and point upward.
        if palm_height >= 0.02 and (
            min(knuckles) - thumb_tip.y > 0.22 * palm_height
            and thumb_joint.y - thumb_tip.y > max(0.1 * palm_height, abs(thumb_joint.x - thumb_tip.x))
        ):
            return "thumbs_up"
        if srs and palm_height >= 0.02 and (
            thumb_tip.y - max(knuckles) > 0.22 * palm_height
            and thumb_tip.y - thumb_joint.y > max(0.1 * palm_height, abs(thumb_joint.x - thumb_tip.x))
        ):
            return "thumbs_down"
        return "closed_fist"
    if finger_states == ["extended", "extended", "folded", "folded"]:
        return "victory_sign"
    if finger_states == ["extended", "folded", "folded", "folded"]:
        return "index_point"
    return None


class GestureDebouncer:
    def __init__(self, stable_frames: int, cooldown_seconds: float, hold_seconds: float = 0.0,
                 *, srs: bool = False) -> None:
        if stable_frames < 1:
            raise ValueError("Gesture stability must require at least one frame.")
        if cooldown_seconds < 0:
            raise ValueError("Gesture cooldown cannot be negative.")
        self.history: deque[str | None] = deque(maxlen=stable_frames)
        self.cooldown_seconds = cooldown_seconds
        self.last_trigger = float("-inf")
        self.hold_seconds = hold_seconds
        self.actions = SRS_GESTURES if srs else GESTURE_ACTIONS
        self.candidate = None
        self.candidate_since = 0.0
        self.triggered_for_hold = False

    def update(self, gesture: str | None, now: float | None = None) -> str | None:
        if gesture not in self.actions:
            gesture = None
        current_time = time.monotonic() if now is None else now
        if gesture != self.candidate:
            self.candidate = gesture
            self.candidate_since = current_time
            self.triggered_for_hold = False
        self.history.append(gesture)
        stable_action = None
        if len(self.history) == self.history.maxlen and len(set(self.history)) == 1:
            stable_action = self.history[0]

        if stable_action is None:
            self.triggered_for_hold = False
            return None
        if current_time - self.candidate_since < self.hold_seconds:
            return None
        if self.triggered_for_hold or current_time - self.last_trigger < self.cooldown_seconds:
            return None
        self.last_trigger = current_time
        self.triggered_for_hold = True
        return self.actions[stable_action][1]

    def feedback(self, now: float) -> tuple[str, float]:
        """Report the hold or cooldown for the pose currently in view."""
        if self.candidate is None:
            return "idle", 0.0
        if self.triggered_for_hold:
            return "release", 1.0
        remaining = self.cooldown_seconds - (now - self.last_trigger)
        if remaining > 0:
            return "cooldown", 1.0 - remaining / self.cooldown_seconds
        frame_progress = self.history.count(self.candidate) / self.history.maxlen
        time_progress = (now - self.candidate_since) / self.hold_seconds if self.hold_seconds else 1.0
        return "hold", min(1.0, frame_progress, time_progress)


def _ensure_model() -> Path:
    if HAND_MODEL_PATH.is_file():
        return HAND_MODEL_PATH
    MODEL_DIR.mkdir(parents=True, exist_ok=True)
    temporary = HAND_MODEL_PATH.with_suffix(".task.tmp")
    try:
        request = urllib.request.Request(
            HAND_MODEL_URL, headers={"User-Agent": "TriSenseAI/1.0"}
        )
        total_bytes = 0
        with urllib.request.urlopen(request, timeout=60) as response:
            with temporary.open("wb") as target:
                while True:
                    chunk = response.read(1024 * 1024)
                    if not chunk:
                        break
                    target.write(chunk)
                    total_bytes += len(chunk)
        if total_bytes < 1_000_000:
            raise RuntimeError("The downloaded hand-landmarker model is incomplete.")
        temporary.replace(HAND_MODEL_PATH)
    except Exception as error:
        temporary.unlink(missing_ok=True)
        raise RuntimeError(
            "Could not download MediaPipe's hand-landmarker model. "
            "Check internet access or place hand_landmarker.task in the models folder."
        ) from error
    return HAND_MODEL_PATH


class HandGestureRecognizer:
    def __init__(self, stable_frames: int = 6, cooldown_seconds: float = 2.0,
                 hold_seconds: float = 0.0, *, srs: bool = False) -> None:
        import mediapipe as mp
        from mediapipe.tasks.python import BaseOptions, vision

        self._mediapipe = mp
        options = vision.HandLandmarkerOptions(
            base_options=BaseOptions(model_asset_path=str(_ensure_model())),
            running_mode=vision.RunningMode.VIDEO,
            num_hands=2,
            min_hand_detection_confidence=0.65,
            min_hand_presence_confidence=0.65,
            min_tracking_confidence=0.6,
        )
        self.detector = vision.HandLandmarker.create_from_options(options)
        self.debouncer = GestureDebouncer(stable_frames, cooldown_seconds, hold_seconds, srs=srs)
        self._last_timestamp_ms = 0
        self._srs = srs

    def process(self, frame: np.ndarray) -> dict[str, Any]:
        rgb = np.ascontiguousarray(frame[:, :, ::-1])
        timestamp_ms = max(time.monotonic_ns() // 1_000_000, self._last_timestamp_ms + 1)
        self._last_timestamp_ms = timestamp_ms
        result = self.detector.detect_for_video(
            self._mediapipe.Image(image_format=self._mediapipe.ImageFormat.SRGB, data=rgb),
            timestamp_ms,
        )

        hand_count = len(result.hand_landmarks)
        raw_gesture = (
            classify_hand_landmarks(result.hand_landmarks[0], srs=self._srs)
            if hand_count == 1
            else None
        )
        hand_center = None
        if hand_count == 1:
            palm = result.hand_landmarks[0]
            hand_center = (
                float(np.mean([palm[index].x for index in (0, 5, 9, 13, 17)])),
                float(np.mean([palm[index].y for index in (0, 5, 9, 13, 17)])),
            )

        now = time.monotonic()
        action = self.debouncer.update(raw_gesture, now)
        phase, progress = self.debouncer.feedback(now)
        actions = SRS_GESTURES if self._srs else GESTURE_ACTIONS
        label = actions[raw_gesture][0] if raw_gesture else "No command gesture"
        points = tuple((point.x, point.y) for point in result.hand_landmarks[0]) if hand_count == 1 else ()
        return {
            "gesture": label,
            "phase": phase,
            "progress": progress,
            "points": points,
            "action": action,
            "hand_count": hand_count,
            "hand_center": hand_center,
        }

    def close(self) -> None:
        self.detector.close()
