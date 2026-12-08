"""One browser-owned PowerPoint show and its single device worker."""

import logging
import re
import threading
import time
from pathlib import Path

import cv2

from modules import storage
from modules.authentication_pipeline import AuthenticationResult, gesture_matches_authenticated_presenter
from modules.face_authentication import FaceAuthenticator
from modules.hand_gesture import HandGestureRecognizer
from modules.presentation_control import PresentationController
from modules.voice_commands import VoiceCommandRecognizer
from modules.voice_identification import MIN_COMMAND_SPEECH_SECONDS, SpeakerVerifier


VOICE_COMMANDS = {
    "start presentation": "start", "end presentation": "end", "pause": "pause",
    "resume": "resume", "next slide": "next", "previous slide": "previous",
    "zoom in": "zoom_in", "zoom out": "zoom_out",
}
SMALL = "zero one two three four five six seven eight nine ten eleven twelve thirteen fourteen fifteen sixteen seventeen eighteen nineteen".split()
TENS = "twenty thirty forty fifty sixty seventy eighty ninety".split()


def _number_words(number):
    if number < 20:
        return SMALL[number]
    if number < 100:
        tens, units = divmod(number, 10)
        return TENS[tens - 2] + (" " + SMALL[units] if units else "")
    scale, word = (1000, "thousand") if number >= 1000 else (100, "hundred")
    major, minor = divmod(number, scale)
    return f"{_number_words(major)} {word}" + (" " + _number_words(minor) if minor else "")


def voice_command(text):
    phrase = " ".join(text.lower().replace("-", " ").split())
    if phrase in VOICE_COMMANDS:
        return VOICE_COMMANDS[phrase]
    if not phrase.startswith("go to slide "):
        return None
    number = phrase.removeprefix("go to slide ")
    if re.fullmatch(r"[0-9]{1,8}", number):
        return f"goto:{int(number)}"
    words = number.split()
    if len(words) > 10 or any(word not in SMALL + TENS + ["hundred", "thousand", "and"] for word in words):
        return None
    if "and" in words:
        separator = words.index("and")
        if (words.count("and") != 1 or separator == 0 or separator == len(words) - 1
                or words[separator - 1] not in {"hundred", "thousand"}):
            return None
    total, group = 0, 0
    for word in words:
        if word in SMALL:
            group += SMALL.index(word)
        elif word in TENS:
            group += 20 + TENS.index(word) * 10
        elif word == "hundred":
            group *= 100
        elif word == "thousand":
            total, group = total + group * 1000, 0
    value = total + group
    canonical = " ".join(word for word in words if word != "and")
    return f"goto:{value}" if value <= 999_999 and canonical == _number_words(value) else None


class BrowserPresentation:
    def __init__(self, user, mode, settings, controller=None, *, evaluation_bind=None):
        self.user, self.mode, self.settings = user, mode, settings
        self.controller = controller or PresentationController(strict_pause=True)
        self.evaluation_bind = evaluation_bind
        self.lock = threading.RLock()
        self.stop = threading.Event()
        self.worker = None
        self.identifier = None
        self.state = "ready"
        self.feedback = ""
        self.position = None
        self.pending_end = 0.0
        self.started = 0.0
        self.finished = None
        self.last_seen = 0.0
        self.last_probe = 0.0

    def launch(self, deck_id, role):
        launched = False
        try:
            self.controller.select_presentation(storage.DATABASE_DIR / "presentations" / f"{deck_id}.pptx")
            self.controller.start()
            launched = True
            self.identifier = storage.begin_show(self.user["id"], deck_id, role, self.mode)
            self.started = self.last_seen = time.monotonic()
            self.state = "running"
            self.feedback = "PowerPoint slideshow started."
            self.worker = threading.Thread(target=self._run, daemon=True, name=f"trisense-{self.mode}")
            self.worker.start()
        except BaseException:
            self.close("startup_failed", exit_show=launched)
            raise

    def status(self):
        with self.lock:
            now = time.monotonic()
            self.last_seen = now
            return dict(id=self.identifier, state=self.state, slide=self.position, feedback=self.feedback,
                        seconds=int((self.finished or now) - self.started) if self.started else 0,
                        confirm=self.pending_end > now)

    def dispatch(self, action, *, confirmed=False, recognized_at=None, observation=None):
        with self.lock:
            if self.stop.is_set():
                return
            if confirmed and (action != "end" or self.pending_end <= time.monotonic()):
                raise ValueError("Request End again before confirming.")
            if action == "end" and not confirmed:
                self.pending_end = time.monotonic() + 15
                self.feedback = "End requested. Confirm in the browser within 15 seconds to end the slideshow."
                return
            self.pending_end = 0
            if action is None:
                self._record("unrecognized", "discarded", "Command not recognized or below confidence.")
                return
            if self.state == "paused" and action not in {"resume", "end"}:
                self._record(action, "rejected", "Resume before issuing slide commands.")
                return
            if action.startswith("zoom"):
                self._record(action, "rejected", "Zoom is unavailable pending the SRS feasibility test.")
                return
            if action == "start":
                self._record(action, "rejected", "This slideshow is already running.")
                return
            if action.startswith("goto:"):
                execute = lambda: self.controller.go_to_slide(int(action.split(":")[1]))
            else:
                execute = {"pause": self.controller.pause, "resume": self.controller.resume,
                           "next": self.controller.next_slide, "previous": self.controller.previous_slide,
                           "end": self.controller.end}[action]
            dispatched_at = time.perf_counter_ns()
            try:
                message = execute()
            except ValueError as error:
                self._observe_execution("rejected", dispatched_at, observation)
                self._record(action, "rejected", str(error))
                return
            except (OSError, RuntimeError):
                self._observe_execution("failed", dispatched_at, observation)
                self._record(action, "failed", f"{action.capitalize()} failed in PowerPoint.")
                return
            self._observe_execution("executed", dispatched_at, observation)
            latency = ((time.monotonic() - recognized_at) * 1000
                       if recognized_at is not None else None)
            self._record(action, "executed", message, latency_ms=latency)
            if action == "end":
                self.close("ended", exit_show=False)
            elif action in {"pause", "resume"}:
                self.state = "paused" if action == "pause" else "running"

    def _observe_execution(self, outcome, started, observation):
        if observation is not None:
            category = "voice_command" if self.mode == "voice" else "gesture"
            observation(category, outcome, (time.perf_counter_ns() - started) / 1e6,
                                     "execution_ms", field="execution")

    def _record(self, command, outcome, message, *, latency_ms=None):
        with self.lock:
            if not self.stop.is_set():
                storage.record_show_command(self.identifier, command, outcome, latency_ms=latency_ms)
                self.feedback = message

    def close(self, outcome, *, exit_show=True):
        with self.lock:
            if self.stop.is_set():
                return
            self.stop.set()
            self.finished = time.monotonic()
            self.pending_end = 0
            if exit_show:
                try:
                    self.controller.end()
                except Exception:
                    self.feedback = "PowerPoint could not confirm that the slideshow closed."
                    outcome = f"{outcome}_close_unconfirmed"
            self.state = outcome
            if self.identifier:
                storage.finish_show(self.identifier, outcome)

    def _probe(self):
        now = time.monotonic()
        with self.lock:
            if self.stop.is_set():
                return False
            if now - self.last_seen > 120:
                self.close("browser_disconnected")
                return False
            if self.pending_end and self.pending_end <= now:
                self.pending_end = 0
                self._record("end", "discarded", "End confirmation expired.")
            if now - self.last_probe >= 2:
                self.last_probe = now
                try:
                    self.position = int(self.controller.slide_position())
                    storage.touch_show(self.identifier, time.time())
                except (OSError, RuntimeError, ValueError):
                    self.position = None
                    self.feedback = "The selected slideshow is no longer accessible."
                    self.close("powerpoint_disconnected", exit_show=False)
                    return False
            return True

    def _run(self):
        try:
            if self.mode == "voice":
                self._voice()
            else:
                self._gesture()
        except Exception:
            logging.getLogger(__name__).exception("Presentation control worker failed")
            with self.lock:
                if not self.stop.is_set():
                    device = "Microphone" if self.mode == "voice" else "Camera"
                    self._record(device.lower(), "failed", f"{device} could not be accessed. Please check the device connection and permissions.")
                    self.close("device_failed")
        finally:
            self.close("worker_stopped")

    def _voice(self):
        path = self.settings.get("voice_command_model_path")
        recognizer = VoiceCommandRecognizer(Path(path).expanduser() if path else None)
        verifier = SpeakerVerifier(float(self.settings["voice_similarity_threshold"]))
        stream = recognizer.listen(self.stop, device=self.user.get("browser_microphone_index"),
                                   command_resolver=voice_command, evaluation_bind=self.evaluation_bind)
        try:
            for event in stream:
                if not self._probe():
                    return
                observation = event.get("observation")
                if observation is not None and "device_open_ms" in event:
                    observation("voice_command", "opened", event["device_open_ms"], "device_open_ms")
                if event["kind"] != "command":
                    continue
                recognized_at = time.monotonic()
                action = event["action"]
                if observation is not None:
                    observation("voice_command", action or "unrecognized", event.get("recognition_ms"))
                if action is not None:
                    user_id = self.user.get("template_id", self.user["id"])
                    speaker_started = time.perf_counter_ns()
                    try:
                        verdict = verifier.verify(user_id, event["audio"],
                                                 minimum_duration_seconds=MIN_COMMAND_SPEECH_SECONDS)
                        verified = verdict["status"] == "verified"
                    except ValueError:
                        verified = False
                    if observation is not None:
                        elapsed = (time.perf_counter_ns() - speaker_started) / 1e6
                        observation("command_speaker", "accept" if verified else "reject",
                                                 elapsed, "speaker_check_ms")
                        observation("voice_command", "accept" if verified else "reject",
                                                 elapsed, "speaker_check_ms", field="authorization")
                    if not verified:
                        self._record(action, "rejected", "The command speaker could not be verified.")
                        continue
                if not self._probe():
                    return
                self.dispatch(action, recognized_at=recognized_at, observation=observation)
        finally:
            stream.close()

    def _gesture(self):
        observation = self.evaluation_bind() if self.evaluation_bind is not None else None
        camera_started = time.perf_counter_ns()
        camera = cv2.VideoCapture(self.user.get("browser_camera_index", self.settings["camera_index"]), cv2.CAP_DSHOW)
        recognizer = None
        try:
            opened = camera.isOpened()
            if observation is not None:
                observation("gesture", "opened" if opened else "device_failure",
                                         (time.perf_counter_ns() - camera_started) / 1e6, "device_open_ms")
            if not opened:
                raise RuntimeError("Camera unavailable")
            face = FaceAuthenticator(float(self.settings["face_distance_threshold"]))
            recognizer = HandGestureRecognizer(int(self.settings["gesture_stable_frames"]),
                                               float(self.settings["gesture_cooldown_seconds"]), 1, srs=True)
            auth = AuthenticationResult("Verified", "Verified", "Authorized", user_id=self.user["id"])
            unsupported_since = None
            unsupported_reported = False
            while self._probe():
                observation = self.evaluation_bind() if self.evaluation_bind is not None else None
                ok, frame = camera.read()
                captured = time.monotonic()
                if not ok or frame is None:
                    if observation is not None:
                        observation("gesture", "device_failure")
                    raise RuntimeError("No camera frame")
                recognition_started = time.perf_counter_ns()
                pose = recognizer.process(frame)
                if observation is not None and pose["action"]:
                    observation("gesture", pose["action"],
                                             (time.perf_counter_ns() - recognition_started) / 1e6)
                if pose["phase"] == "idle":
                    if unsupported_since is None:
                        unsupported_since = captured
                    if not unsupported_reported and captured - unsupported_since >= 1:
                        with self.lock:
                            if not self.pending_end and not self.stop.is_set():
                                self.feedback = "No supported gesture was detected."
                                unsupported_reported = True
                else:
                    unsupported_since = None
                    unsupported_reported = False
                if not pose["action"]:
                    continue
                recognized_at = time.monotonic()
                boxes = face.detect_face_boxes(frame)
                match = face.recognize(frame, self.user["id"]) if len(boxes) == 1 else {}
                authorized = gesture_matches_authenticated_presenter(
                    auth, self.user, match, len(boxes), pose["hand_count"], boxes[0] if boxes else None,
                    pose["hand_center"], (frame.shape[1], frame.shape[0]),
                ) and time.monotonic() - captured <= 1
                if observation is not None:
                    observation("gesture", "accept" if authorized else "reject", None,
                                             timing=None, field="authorization")
                if not authorized:
                    self._record(pose["action"], "rejected", "Keep your verified face and one nearby hand in view.")
                    continue
                self.dispatch(pose["action"], recognized_at=recognized_at, observation=observation)
        finally:
            try:
                if recognizer:
                    recognizer.close()
            finally:
                camera.release()
