"""Local Windows device capture for browser login and enrollment."""

import logging
import time
from pathlib import Path

import cv2
import sounddevice

from modules.authentication_pipeline import FaceMovementChallenge, VOICE_CHALLENGE_WORDS
from modules import storage
from modules.face_authentication import FaceAuthenticator
from modules.voice_commands import VoiceCommandRecognizer
from modules.voice_identification import (
    SpeakerVerifier, TARGET_SAMPLE_RATE, VOICE_ENROLLMENT_MIN_SECONDS,
    has_voiced_content, record_audio, trim_recording_silence,
)


def discover_devices(settings):
    """Probe the configured DirectShow index and common USB device indexes."""
    indexes = sorted({*range(5), int(settings["camera_index"])})
    cameras = []
    for index in indexes:
        camera = cv2.VideoCapture(index, cv2.CAP_DSHOW)
        try:
            if camera.isOpened():
                cameras.append(index)
        finally:
            camera.release()
    microphones = [
        (index, str(device["name"])) for index, device in enumerate(sounddevice.query_devices())
        if device["max_input_channels"] > 0
    ]
    return cameras, microphones


FACE_DETECTION_GAP_SECONDS = 0.45


def _overlaps_previous_face(previous, current):
    x, y, width, height = previous
    left, top, w, h = current
    overlap_w = max(0, min(x + width, left + w) - max(x, left))
    overlap_h = max(0, min(y + height, top + h) - max(y, top))
    return overlap_w * overlap_h >= 0.5 * max(width * height, w * h)


def capture_face(settings, direction, count=1, presenter_id=None, preview=None, deadline=None):
    if deadline is None:
        deadline = time.monotonic() + 15
    started = time.perf_counter()
    logger = logging.getLogger("web_app")
    frame_count = 0
    detect_seconds = 0.0
    face = FaceAuthenticator(float(settings["face_distance_threshold"]))
    camera = cv2.VideoCapture(int(settings["camera_index"]), cv2.CAP_DSHOW)
    challenge = FaceMovementChallenge(direction)
    verifying = presenter_id is not None
    if verifying:
        count = 3
    frames = []
    matches = 0
    live = False
    last_box = None
    last_seen = 0.0
    interrupted = False
    try:
        if not camera.isOpened():
            camera.release()
            camera = cv2.VideoCapture(int(settings["camera_index"]), cv2.CAP_MSMF)
        if not camera.isOpened():
            raise CameraCaptureError("Windows could not open the selected camera. Close other camera apps and check camera access.")
        logger.info("Camera opened elapsed_ms=%d", (time.perf_counter() - started) * 1000)
        while time.monotonic() < deadline:
            ok, frame = camera.read()
            if not ok or frame is None or frame.size == 0:
                raise CameraCaptureError("The camera opened but did not deliver a usable frame. Reconnect it and retry.")
            if frame_count == 0:
                logger.info("First usable camera frame elapsed_ms=%d", (time.perf_counter() - started) * 1000)
            detection_started = time.perf_counter()
            boxes = face.detect_face_boxes(frame)
            detect_seconds += time.perf_counter() - detection_started
            frame_count += 1
            now = time.monotonic()
            if now >= deadline:
                break
            if len(boxes) != 1:
                interrupted = True
                frames.clear()
                matches = 0
                if boxes or live or now - last_seen > FACE_DETECTION_GAP_SECONDS:
                    challenge = FaceMovementChallenge(direction)
                    live = False
                    last_box = None
                if preview is not None:
                    phase = "reacquire" if last_box is not None else "position"
                    preview(frame, boxes, 0, count, challenge.reference, phase)
                continue
            box = boxes[0]
            if interrupted and last_box is not None and (
                now - last_seen > FACE_DETECTION_GAP_SECONDS
                or not _overlaps_previous_face(last_box, box)
            ):
                challenge = FaceMovementChallenge(direction)
                live = False
            last_box, last_seen = box, now
            interrupted = False
            centered = challenge.update(box)
            live = live or centered
            if live and not centered:
                frames.clear()
                matches = 0
                if preview is not None:
                    preview(frame, boxes, 0, count, challenge.reference, "return")
                continue
            if live:
                frames.append(frame)
                if verifying:
                    result = face.recognize(frame, presenter_id, boxes=boxes)
                    matches += result["status"] == "verified"
            phase = "collect" if live else "return" if challenge.moved else "move"
            if len(frames) == count:
                phase = "process"
            if preview is not None:
                preview(frame, boxes, len(frames), count, challenge.reference, phase)
            if len(frames) == count:
                if time.monotonic() < deadline:
                    if verifying:
                        logger.info("Face verification frames=%d matched=%d", count, matches)
                        if matches < 2:
                            return None
                    return frames
                break
    finally:
        camera.release()
        if frame_count:
            logger.info("Camera released frames=%d mean_detector_ms=%.1f processed_fps=%.1f",
                        frame_count, 1000 * detect_seconds / frame_count,
                        frame_count / (time.perf_counter() - started))
    raise TimeoutError("Keep exactly one face visible, follow the movement prompt, and retry.")


class CameraCaptureError(RuntimeError):
    pass


def microphone_inputs():
    return [(index, str(device["name"])) for index, device in enumerate(sounddevice.query_devices())
            if device["max_input_channels"] > 0]


def capture_phrase(settings, phrase, progress=None, report=None, *, enrollment=False):
    model = settings.get("voice_command_model_path")
    recognizer = VoiceCommandRecognizer(Path(model).expanduser() if model else None)
    if progress is None:
        recognizer.prepare()
        audio = record_audio(5, device=settings.get("microphone_index"))
    else:
        duration = 6
        audio = record_audio(duration, device=settings.get("microphone_index"),
                             progress=lambda level, seconds: progress(
                                 "ready" if seconds > duration - 0.65 else "record", level, seconds))
        progress("speech", 0, 0)
    if not has_voiced_content(audio):
        raise TimeoutError("No usable speech was detected. Test the selected microphone and try again.")
    if enrollment and trim_recording_silence(audio).size < TARGET_SAMPLE_RATE * VOICE_ENROLLMENT_MIN_SECONDS:
        raise TimeoutError("This sample was too short for the voice profile. Say the four words slowly over at least two seconds.")
    # Decode against the complete vocabulary, never the expected phrase alone.
    heard = recognizer.transcribe(audio, vocabulary=VOICE_CHALLENGE_WORDS)["text"]
    matched = heard.casefold().split() == phrase.casefold().split()
    if report is not None:
        report(heard, matched)
    if not matched:
        return None
    return audio


def verify_speaker(settings, presenter, audio):
    storage.validate_biometric_references("voice", presenter_id=presenter["id"])
    verifier = SpeakerVerifier(float(settings["voice_similarity_threshold"]))
    return verifier.verify(presenter.get("template_id", presenter["id"]), audio)["status"] == "verified"
