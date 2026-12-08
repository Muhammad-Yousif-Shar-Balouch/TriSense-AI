"""Compare two local camera captures without signing in or saving biometric data."""

import time
import sqlite3
from contextlib import closing
from pathlib import Path

import cv2
import numpy as np

from modules import storage
from modules.face_authentication import FaceAuthenticator


def main():
    database = storage.USERS_FILE.with_suffix(".sqlite3").resolve()
    with closing(sqlite3.connect(database.as_uri() + "?mode=ro", uri=True)) as connection:
        migrations = connection.execute(
            "SELECT name FROM migrations WHERE name IN ('users-json') OR name LIKE 'protected-biometrics:%'"
        ).fetchall()
        private_roots = [Path(name.split(":", 1)[1]) for (name,) in migrations
                         if name.startswith("protected-biometrics:")]
        if ("users-json",) not in migrations or len(private_roots) != 1:
            raise SystemExit("An initialized presenter store is required.")
        storage.FACE_DIR = private_roots[0] / "face_encodings"
        storage.VOICE_DIR = private_roots[0] / "voice_profiles"
        if not all(path.is_dir() for path in
                   (storage.DATABASE_DIR, storage.MODEL_DIR, storage.FACE_DIR, storage.VOICE_DIR)):
            raise SystemExit("The existing presenter storage directories are required.")
        presenters = [user for user in storage.list_users()
                      if user.get("face_enrolled") and "disabled_at" not in user]
        if len(presenters) != 1:
            raise SystemExit("This diagnostic requires exactly one active face-enrolled presenter.")
        presenter = presenters[0]
        record = connection.execute(
            "SELECT face_template, voice_template FROM presenters WHERE id = ?", (presenter["id"],)
        ).fetchone()
    template_id = presenter.get("template_id", presenter["id"])
    if (not record or not all(record)
            or Path(record[0]) != storage.user_face_path(template_id)
            or Path(record[1]) != storage.user_voice_path(template_id)):
        raise SystemExit("Account and template mapping disagree. No camera capture was started.")

    settings = storage.load_settings()
    matcher = FaceAuthenticator(float(settings["face_distance_threshold"]))
    saved = matcher._get_recognizer(template_id, Path(record[0]))
    index = int(presenter.get("browser_camera_index", settings["camera_index"]))
    title = "TriSense local comparison (Esc to cancel)"
    cv2.namedWindow(title, cv2.WINDOW_NORMAL)
    try:
        ready = np.zeros((160, 760, 3), dtype=np.uint8)
        cv2.putText(ready, "When ready, press Space to enable the camera.", (20, 90),
                    cv2.FONT_HERSHEY_SIMPLEX, 0.75, (255, 255, 255), 2)
        cv2.imshow(title, ready)
        ready_deadline = time.monotonic() + 45
        while time.monotonic() < ready_deadline:
            key = cv2.waitKey(80)
            if key == 27 or cv2.getWindowProperty(title, cv2.WND_PROP_VISIBLE) < 1:
                print("Diagnostic result: window closed or cancelled before camera capture.")
                return
            if key == 32:
                break
        else:
            print("Diagnostic result: camera was not started.")
            return

        camera = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        try:
            if not camera.isOpened():
                camera.release()
                camera = cv2.VideoCapture(index, cv2.CAP_MSMF)
            if not camera.isOpened():
                raise SystemExit("Diagnostic result: camera unavailable.")
            groups = [[], []]
            stage = 0
            sample_at = 0.0
            deadline = time.monotonic() + 25
            while time.monotonic() < deadline:
                ok, frame = camera.read()
                if not ok or frame is None or not frame.size:
                    raise SystemExit("Diagnostic result: camera did not deliver a usable frame.")
                boxes = matcher.detect_face_boxes(frame)
                now = time.monotonic()
                if stage == 1:
                    prompt = "Move out of view, then return to the center."
                    if not boxes:
                        stage = 2
                        sample_at = now + 1
                else:
                    group = groups[stage // 2]
                    prompt = f"Face the camera and hold still ({len(group)}/10)."
                    if len(boxes) == 1 and now >= sample_at:
                        group.extend(matcher.extract_faces(frame, boxes))
                        sample_at = now + 0.15
                    elif len(boxes) != 1:
                        group.clear()
                    if len(group) == 10:
                        if stage == 2:
                            break
                        stage = 1
                image = cv2.flip(frame, 1)
                cv2.putText(image, prompt, (12, 30), cv2.FONT_HERSHEY_SIMPLEX,
                            0.62, (0, 255, 255), 2)
                cv2.imshow(title, image)
                if cv2.waitKey(1) == 27:
                    print("Diagnostic result: cancelled.")
                    return
            else:
                print("Diagnostic result: two separate captures were not completed.")
                return
        finally:
            camera.release()

        temporary = cv2.face.LBPHFaceRecognizer_create()
        temporary.train(groups[0], np.ones(len(groups[0]), dtype=np.int32))
        for description, recognizer in (("Saved template", saved), ("Fresh in-memory template", temporary)):
            matches = sum(label == 1 and distance <= matcher.threshold
                          for label, distance in map(recognizer.predict, groups[1]))
            print(f"{description}: {matches} of {len(groups[1])} frames matched.")
    finally:
        cv2.destroyAllWindows()


if __name__ == "__main__":
    main()
