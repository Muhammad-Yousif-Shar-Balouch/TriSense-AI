from pathlib import Path
import threading
from typing import Any

import cv2
import numpy as np

from modules.storage import (
    BIOMETRIC_ENROLLMENT_LOCK,
    DuplicateEnrollmentError,
    list_users,
    user_face_path,
)
from modules import storage


class FaceAuthenticator:
    """Local LBPH face-template enrollment and recognition."""

    def __init__(self, threshold: float = 65.0) -> None:
        if not hasattr(cv2, "face") or not hasattr(cv2.face, "LBPHFaceRecognizer_create"):
            raise RuntimeError(
                "OpenCV face recognition is unavailable. Install opencv-contrib-python."
            )
        if threshold <= 0:
            raise ValueError("The face-distance threshold must be positive.")
        self.threshold = threshold
        self.detector = cv2.CascadeClassifier(
            str(Path(cv2.data.haarcascades) / "haarcascade_frontalface_default.xml")
        )
        if self.detector.empty():
            raise RuntimeError("OpenCV's frontal-face detector could not be loaded.")
        self._recognizers: dict[str, tuple[int, cv2.face.LBPHFaceRecognizer]] = {}
        self._detector_lock = threading.Lock()
        self._local_contrast = cv2.createCLAHE(clipLimit=2.0, tileGridSize=(8, 8))
        self._recognizer_lock = threading.Lock()
        self._recognizer_cache_lock = threading.Lock()

    def detect_face_boxes(self, frame: np.ndarray) -> list[tuple[int, int, int, int]]:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        with self._detector_lock:
            faces = self.detector.detectMultiScale(
                gray, scaleFactor=1.1, minNeighbors=6, minSize=(90, 90)
            )
            if len(faces) == 0:
                faces = self.detector.detectMultiScale(
                    self._local_contrast.apply(gray), scaleFactor=1.1, minNeighbors=6, minSize=(90, 90)
                )
        return [
            tuple(int(value) for value in box)
            for box in sorted(faces, key=lambda box: box[2] * box[3], reverse=True)
        ]

    def extract_faces(self, frame: np.ndarray, boxes=None) -> list[np.ndarray]:
        gray = cv2.cvtColor(frame, cv2.COLOR_BGR2GRAY)
        crops = []
        for x, y, width, height in (self.detect_face_boxes(frame) if boxes is None else boxes):
            crop = gray[y : y + height, x : x + width]
            crop = cv2.equalizeHist(crop)
            crops.append(cv2.resize(crop, (200, 200), interpolation=cv2.INTER_AREA))
        return crops

    def enroll(self, user_id: str, frames: list[np.ndarray], samples_required: int = 10, *,
               previous_template: str | None = None) -> int:
        if samples_required < 1:
            raise ValueError("At least one face sample is required.")
        samples: list[np.ndarray] = []
        for frame in frames:
            faces = self.extract_faces(frame)
            if len(faces) == 1:
                samples.append(faces[0])
        if len(samples) < samples_required:
            raise ValueError(
                f"Only {len(samples)} usable face samples were captured; "
                f"at least {samples_required} are required."
            )

        with BIOMETRIC_ENROLLMENT_LOCK:
            if self._find_duplicate_samples(samples, user_id, previous_template=previous_template):
                raise DuplicateEnrollmentError()
            recognizer = cv2.face.LBPHFaceRecognizer_create()
            labels = np.ones(len(samples), dtype=np.int32)
            recognizer.train(samples, labels)
            path = user_face_path(user_id)
            temporary = path.with_suffix(".tmp.yml")
            recognizer.write(str(temporary))
            temporary.replace(path)
            with self._recognizer_cache_lock:
                self._recognizers[user_id] = (path.stat().st_mtime_ns, recognizer)
        return len(samples)

    def recognize(
        self, frame: np.ndarray, user_id: str | None = None, *, boxes=None
    ) -> dict[str, Any]:
        faces = self.extract_faces(frame) if boxes is None else self.extract_faces(frame, boxes)
        if not faces:
            return {"status": "pending", "name": None, "distance": None}

        users = [user for user in list_users() if user.get("face_enrolled")]
        if user_id is not None:
            storage.validate_biometric_references("face", presenter_id=user_id)
            users = [user for user in users if user.get("id") == user_id]
            if not users:
                raise storage.BiometricTemplateError("The selected presenter has no enrolled face template.")
        best_user = None
        best_distance = float("inf")
        for user in users:
            template_id = user.get("template_id", user["id"])
            path = user_face_path(template_id)
            if not path.is_file():
                if user_id is not None:
                    raise storage.BiometricTemplateError("The enrolled face template is missing.")
                continue
            recognizer = self._get_recognizer(template_id, path)
            with self._recognizer_lock:
                label, distance = recognizer.predict(faces[0])
            if label == 1 and distance < best_distance:
                best_user = user
                best_distance = float(distance)

        if best_user is None or best_distance > self.threshold:
            return {"status": "failed", "name": None, "distance": None}
        return {
            "status": "verified",
            "name": best_user["name"],
            "user_id": best_user["id"],
            "distance": best_distance,
        }

    def find_duplicate(
        self,
        frames: list[np.ndarray],
        exclude_user_id: str | None = None,
    ) -> str | None:
        """Return the ID of an existing face match, or None."""
        samples: list[np.ndarray] = []
        for frame in frames:
            faces = self.extract_faces(frame)
            if len(faces) == 1:
                samples.append(faces[0])
        return self._find_duplicate_samples(samples, exclude_user_id)

    def _find_duplicate_samples(
        self,
        samples: list[np.ndarray],
        exclude_user_id: str | None = None,
        *,
        previous_template: str | None = None,
    ) -> str | None:
        if not samples:
            return None
        with BIOMETRIC_ENROLLMENT_LOCK:
            storage.validate_biometric_references("face", (exclude_user_id, previous_template))
            for path in storage.FACE_DIR.glob("*.yml"):
                if path.name.endswith(".tmp.yml"):
                    continue
                user_id = path.stem
                if user_id in (exclude_user_id, previous_template):
                    continue
                try:
                    recognizer = self._get_recognizer(user_id, path)
                except (OSError, ValueError, cv2.error) as error:
                    raise storage.BiometricTemplateError(
                        f"Cannot check for duplicate faces because stored template {path.name} "
                        "could not be read. Have the workstation administrator repair it before retrying."
                    ) from error
                for sample in samples:
                    with self._recognizer_lock:
                        label, distance = recognizer.predict(sample)
                    if label == 1 and distance <= self.threshold:
                        return user_id
        return None

    def _get_recognizer(self, user_id: str, path: Path) -> cv2.face.LBPHFaceRecognizer:
        modified = path.stat().st_mtime_ns
        with self._recognizer_cache_lock:
            cached = self._recognizers.get(user_id)
            if cached and cached[0] == modified:
                return cached[1]
            recognizer = cv2.face.LBPHFaceRecognizer_create()
            recognizer.read(str(path))
            labels = recognizer.getLabels()
            if (recognizer.empty() or labels is None or not labels.size
                    or not np.all(labels == 1) or len(recognizer.getHistograms()) != labels.size):
                raise storage.BiometricTemplateError("The enrolled face template is invalid or incompatible.")
            self._recognizers[user_id] = (modified, recognizer)
            return recognizer
