import tempfile
import unittest
import re
import subprocess
import sys
from concurrent.futures import ThreadPoolExecutor
from io import BytesIO
from pathlib import Path
from threading import Barrier
from unittest.mock import Mock, patch

import numpy as np

from modules import profile_recovery, storage
from modules.face_authentication import FaceAuthenticator
import web_app
from modules.browser_presentation import BrowserPresentation, voice_command


class BrowserTests(unittest.TestCase):
    def test_capture_preview_is_only_available_during_an_authorized_capture(self):
        self.assertEqual(self.get("/capture-preview").status_code, 404)
        denied = self.get("/capture/face")
        self.assertEqual(denied.status_code, 403)
        self.assertIn(b"Capture step unavailable", denied.data)
        self.get("/entry/signup")
        self.assertEqual(self.post("/entry/signup", name="Preview fixture", consent="on").status_code, 303)
        page = self.get("/capture/face")
        self.assertIn(b'data-preview="/capture-preview"', page.data)
        attempt = re.search(rb'name="attempt" value="([^"]+)"', page.data)[1].decode()
        self.assertEqual(self.get("/capture-preview").status_code, 404)
        with patch.object(web_app.browser_biometrics, "capture_face",
                          side_effect=web_app.browser_biometrics.CameraCaptureError("Camera fixture failure")):
            retry = self.post("/capture/face")
            self.assertEqual(retry.status_code, 503)
            self.assertIn(b'data-preview="/capture-preview"', retry.data)
        with patch.object(web_app.browser_biometrics, "capture_face") as capture:
            self.assertEqual(self.post("/capture/face", attempt=attempt).status_code, 409)
        capture.assert_not_called()
        with patch.object(web_app.browser_biometrics, "capture_face", return_value=[object()]):
            self.assertEqual(self.post("/capture/face").location, "/capture/voice")
        self.assertEqual(self.get("/capture-preview").status_code, 404)
        self.assertEqual(self.get("/capture/face").status_code, 403)

    def test_camera_matches_only_after_real_movement_state_returns_to_center(self):
        biometrics = web_app.browser_biometrics
        camera = Mock()
        camera.isOpened.return_value = True
        center, missed, shifted, returned, held, held_again = (Mock(size=1) for _ in range(6))
        camera.read.side_effect = [(True, frame) for frame in (center, missed, shifted, returned, held, held_again)]
        preview = Mock()
        with (patch.object(biometrics.cv2, "VideoCapture", return_value=camera),
              patch.object(biometrics, "FaceAuthenticator") as authenticator):
            face = authenticator.return_value
            face.detect_face_boxes.side_effect = [
                [(100, 30, 100, 100)], [], [(126, 30, 100, 100)], [(104, 30, 100, 100)],
                [(104, 30, 100, 100)], [(104, 30, 100, 100)],
            ]
            face.recognize.side_effect = [{"status": "failed"}, {"status": "verified"}, {"status": "verified"}]
            result = biometrics.capture_face(
                {"face_distance_threshold": 70, "camera_index": 0}, 1,
                presenter_id="fixture", preview=preview,
            )
        self.assertEqual(result, [returned, held, held_again])
        self.assertEqual([call.args[0] for call in face.recognize.call_args_list],
                         [returned, held, held_again])
        self.assertEqual([call.args[-1] for call in preview.call_args_list],
                         ["move", "reacquire", "return", "collect", "collect", "process"])
        camera.release.assert_called_once()

    def test_enrollment_restarts_sample_group_when_face_leaves_center(self):
        biometrics = web_app.browser_biometrics
        camera = Mock()
        names = ("initial", "shifted", "returned", "drifted", "first", "second")
        frames = {name: Mock(size=1) for name in names}
        camera.read.side_effect = [(True, frames[name]) for name in names]
        center = (100, 30, 100, 100)
        shifted = (126, 30, 100, 100)
        with (patch.object(biometrics.cv2, "VideoCapture", return_value=camera),
              patch.object(biometrics, "FaceAuthenticator") as authenticator):
            authenticator.return_value.detect_face_boxes.side_effect = [
                [center], [shifted], [center], [shifted], [center], [center],
            ]
            result = biometrics.capture_face(
                {"face_distance_threshold": 65, "camera_index": 0}, 1, count=2
            )
        self.assertEqual(result, [frames["first"], frames["second"]])
        camera.release.assert_called_once()

    def test_signup_phrase_mismatch_retries_without_discarding_face_enrollment(self):
        self.get("/entry/signup")
        self.post("/entry/signup", name="Phrase fixture", consent="on")
        self.get("/capture/face")
        with patch.object(web_app.browser_biometrics, "capture_face", return_value=[object()]):
            self.assertEqual(self.post("/capture/face").location, "/capture/voice")
        now = web_app.time.monotonic()
        with patch.object(web_app.time, "monotonic", return_value=now + 125):
            self.assertIn(b"Continue registration", self.get("/start").data)
            page = self.get("/capture/voice")
        attempt = re.search(rb'name="attempt" value="([^"]+)"', page.data)[1].decode()

        def reject(_settings, expected, _progress, report, **_kwargs):
            report("different words", False)
            return None

        with (patch.object(web_app, "new_voice_challenge", return_value="new test phrase now"),
              patch.object(web_app.browser_biometrics, "capture_phrase", side_effect=reject)):
            retry = self.post("/capture/voice")
        self.assertEqual(retry.status_code, 422)
        self.assertIn(b"Voice sample 1 of 3", retry.data)
        self.assertIn(b"new test phrase now", retry.data)
        self.assertIn(b"different words", retry.data)
        with patch.object(web_app.browser_biometrics, "capture_phrase") as capture:
            replay = self.post("/capture/voice", attempt=attempt)
        self.assertEqual(replay.status_code, 409)
        self.assertNotIn(b"different words", replay.data)
        capture.assert_not_called()
        self.assertEqual(self.get("/capture/face").status_code, 403)

    def test_voice_challenge_rejects_wrong_order_and_unknown_words(self):
        biometrics = web_app.browser_biometrics
        audio = object()
        with (patch.object(biometrics, "record_audio", return_value=audio),
              patch.object(biometrics, "has_voiced_content", return_value=True),
              patch.object(biometrics, "VoiceCommandRecognizer") as model):
            transcribe = model.return_value.transcribe
            transcribe.side_effect = [
                {"text": "apple green water book"},
                {"text": "green apple water book [unk]"},
                {"text": "green apple water book"},
            ]
            phrase = "green apple water book"
            self.assertIsNone(biometrics.capture_phrase({}, phrase))
            self.assertIsNone(biometrics.capture_phrase({}, phrase))
            self.assertIs(biometrics.capture_phrase({}, phrase), audio)
            transcribe.assert_called_with(audio, vocabulary=biometrics.VOICE_CHALLENGE_WORDS)

    def test_microphone_failure_allows_a_fresh_voice_challenge(self):
        self.get("/entry/signup")
        self.post("/entry/signup", name="Microphone fixture", consent="on")
        self.get("/capture/face")
        with patch.object(web_app.browser_biometrics, "capture_face", return_value=[object()]):
            self.assertEqual(self.post("/capture/face").location, "/capture/voice")
        self.get("/capture/voice")
        with (patch.object(web_app, "new_voice_challenge", return_value="new test phrase now"),
              patch.object(web_app.browser_biometrics, "capture_phrase",
                           side_effect=web_app.MicrophoneInitializationError("Device unavailable"))):
            retry = self.post("/capture/voice")
        self.assertEqual(retry.status_code, 503)
        self.assertIn(b"Retry recording", retry.data)
        self.assertIn(b"new test phrase now", retry.data)
        with patch.object(web_app.browser_biometrics, "capture_phrase", return_value=object()) as capture:
            self.assertEqual(self.post("/capture/voice").location, "/capture/voice")
        self.assertEqual(capture.call_args.args[1], "new test phrase now")
        self.assertIn(b"Voice sample 2 of 3", self.get("/capture/voice").data)

    def test_expired_lock_is_audited_once_without_a_new_login_result(self):
        user_id = self.user["id"]
        for _ in range(3):
            storage.record_login_outcome(user_id, False, now=100)
        self.assertEqual(storage.refresh_login_lock(user_id, now=399), 1)
        self.assertEqual(storage.refresh_login_lock(user_id, now=400), 0)
        self.assertEqual(storage.refresh_login_lock(user_id, now=401), 0)
        self.assertEqual(storage.get_user(user_id)["login_failures"], 0)
        _, events = storage.presenter_activity(user_id)
        self.assertEqual([row for row in events if row[1] == "account_unlocked"],
                         [(400, "account_unlocked", "Login lock expired")])

    def test_face_verification_at_step_deadline_times_out_without_counting_failure(self):
        self.get("/entry/login")
        self.post("/entry/login", name=self.user["name"])
        self.get("/capture/face")
        started = web_app.time.monotonic()
        with patch.object(web_app.time, "monotonic", return_value=started) as clock:
            def finish_at_deadline(*_args):
                clock.return_value = started + web_app.BIOMETRIC_STEP_SECONDS
                return [object()]
            with patch.object(web_app.browser_biometrics, "capture_face", side_effect=finish_at_deadline):
                self.assertEqual(self.post("/capture/face").status_code, 408)
        self.assertEqual(storage.get_user(self.user["id"]).get("login_failures", 0), 0)
        self.assertEqual(self.get("/capture/voice").status_code, 403)

    def test_voice_replacement_expires_and_records_only_successful_publication(self):
        observations = []
        self.app = web_app.create_app(evaluation_observer=lambda *sample: observations.append(sample))
        self.client = self.app.test_client()
        self.login()
        self.get("/workspace")
        self.post("/workspace", role="Student")
        user_id = self.user["id"]
        storage.user_face_path(user_id).write_bytes(b"current face")
        storage.user_voice_path(user_id).write_bytes(b"old voice")

        def authorize(speaker_matches):
            self.post("/profile/biometrics", modality="voice")
            with patch.object(web_app.browser_biometrics, "capture_face", return_value=[object()]):
                self.post("/capture/face")
            with (patch.object(web_app.browser_biometrics, "capture_phrase", return_value=object()),
                  patch.object(web_app.browser_biometrics, "verify_speaker", return_value=speaker_matches)):
                return self.post("/capture/voice")

        self.assertEqual(authorize(False).status_code, 403)
        self.assertEqual(self.post("/capture/replacement-voice").status_code, 403)
        self.assertEqual(authorize(True).location, "/capture/replacement-voice")
        with patch.object(web_app.time, "monotonic", return_value=web_app.time.monotonic() + 76):
            self.assertEqual(self.post("/capture/replacement-voice").status_code, 403)
        self.assertEqual(storage.user_voice_path(user_id).read_bytes(), b"old voice")
        self.assertEqual(authorize(True).location, "/capture/replacement-voice")

        def write_voice(draft_id, recordings, **_kwargs):
            self.assertEqual(len(recordings), 3)
            storage.user_voice_path(draft_id).write_bytes(b"new voice")

        with (patch.object(web_app.browser_biometrics, "capture_phrase", return_value=object()),
              patch.object(web_app.SpeakerVerifier, "enroll", side_effect=write_voice)):
            for _ in range(2):
                self.assertEqual(self.post("/capture/replacement-voice").location, "/capture/replacement-voice")
            self.assertEqual(self.post("/capture/replacement-voice").location, "/profile")
        updated = storage.get_user(user_id)
        self.assertEqual(storage.user_face_path(updated["template_id"]).read_bytes(), b"current face")
        self.assertEqual(storage.user_voice_path(updated["template_id"]).read_bytes(), b"new voice")
        self.assertEqual([detail for _, event, detail in storage.presenter_activity(user_id)[1]
                          if event == "biometric_reenrolled"], ["voice"])
        self.assertIn(("speaker", "reject"), [(category, outcome) for category, outcome, _ in observations])
        self.assertTrue(all(duration >= 0 for _, _, duration in observations))

    def test_face_replacement_requires_both_checks_and_rolls_back_before_retry(self):
        self.login()
        self.get("/workspace")
        self.post("/workspace", role="Student")
        user_id = self.user["id"]
        storage.user_face_path(user_id).write_bytes(b"old face")
        storage.user_voice_path(user_id).write_bytes(b"current voice")

        def authorize():
            self.assertEqual(self.post("/profile/biometrics", modality="face").location, "/capture/face")
            self.assertEqual(self.post("/capture/replacement-face").status_code, 403)
            with patch.object(web_app.browser_biometrics, "capture_face", return_value=[object()]):
                self.assertEqual(self.post("/capture/face").location, "/capture/voice")
            with (patch.object(web_app.browser_biometrics, "capture_phrase", return_value=object()),
                  patch.object(web_app.browser_biometrics, "verify_speaker", return_value=True)):
                self.assertEqual(self.post("/capture/voice").location, "/capture/replacement-face")

        def write_new(draft_id, *_args, **_kwargs):
            storage.user_face_path(draft_id).write_bytes(b"new face")

        with (patch.object(web_app.browser_biometrics, "capture_face", return_value=[object()]),
              patch.object(web_app.FaceAuthenticator, "enroll", side_effect=write_new)):
            authorize()
            original_store = storage._store_presenter
            def fail_publication(connection, user):
                if user["id"] == user_id and "template_id" in user:
                    raise web_app.sqlite3.OperationalError("fixture write failure")
                original_store(connection, user)
            with patch.object(storage, "_store_presenter", side_effect=fail_publication):
                self.assertEqual(self.post("/capture/replacement-face").status_code, 503)
            self.assertEqual(storage.user_face_path(user_id).read_bytes(), b"old face")
            self.assertEqual(storage.user_voice_path(user_id).read_bytes(), b"current voice")
            self.assertFalse(any(event == "biometric_reenrolled" for _, event, _ in
                                 storage.presenter_activity(user_id)[1]))
            authorize()
            self.assertEqual(self.post("/capture/replacement-face").location, "/profile")
        self.assertEqual(self.post("/capture/replacement-face").status_code, 403)
        updated = storage.get_user(user_id)
        self.assertEqual(updated["browser_role"], "Student")
        self.assertEqual(storage.user_face_path(updated["template_id"]).read_bytes(), b"new face")
        self.assertEqual(storage.user_voice_path(updated["template_id"]).read_bytes(), b"current voice")
        self.assertFalse(storage.user_face_path(user_id).exists())
        self.assertEqual(storage.presenter_activity(user_id)[1][0][1:], ("biometric_reenrolled", "face"))

    def test_registration_event_is_written_once_and_retained_until_purge(self):
        draft = storage.create_user("Disposable draft", True, enrollment_draft=True)
        user_id = draft["id"]
        storage.update_user(user_id, face_enrolled=True)
        self.assertEqual(storage.presenter_activity(user_id)[1], [])
        storage.update_user(user_id, voice_enrolled=True)
        storage.update_user(user_id, voice_enrolled=True)
        _, entries = storage.presenter_activity(user_id)
        self.assertEqual([(event, detail) for _, event, detail in entries],
                         [("registration_completed", "Face and voice enrollment completed")])
        self.assertGreater(entries[0][0], 0)
        self.assertNotIn(entries[0], storage.presenter_activity(self.user["id"])[1])
        storage.disable_presenter(user_id)
        deadline = storage.get_user(user_id)["disabled_at"] + storage.ACCOUNT_RETENTION_SECONDS
        self.assertEqual(storage.purge_disabled_presenters(now=deadline - 1), 0)
        self.assertEqual(len(storage.presenter_activity(user_id)[1]), 2)
        self.assertEqual(storage.purge_disabled_presenters(now=deadline), 1)
        self.assertEqual(storage.presenter_activity(user_id)[1], [])

    def setUp(self):
        directory = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.enterContext(patch.multiple(
            storage, DATABASE_DIR=directory, USERS_FILE=directory / "users.json",
            SETTINGS_FILE=directory / "settings.json", FACE_DIR=directory / "faces",
            VOICE_DIR=directory / "voices", MODEL_DIR=directory / "models"))
        user = storage.create_user("Test presenter", True)
        self.user = storage.update_user(user["id"], face_enrolled=True, voice_enrolled=True,
                                        voice_template_version=3)
        self.app = web_app.create_app()
        self.client = self.app.test_client()

    def get(self, path, **kwargs):
        return self.client.get(path, base_url="http://127.0.0.1", **kwargs)

    def post(self, path, **data):
        if path in {"/capture/face", "/capture/voice"} and "attempt" not in data:
            response = self.get(path)
            attempt = re.search(rb'name="attempt" value="([^"]+)"', response.data)
            if attempt:
                data["attempt"] = attempt[1].decode()
        with self.client.session_transaction(base_url="http://127.0.0.1") as session:
            csrf = session["csrf"]
        return self.client.post(path, data={"csrf": csrf, **data}, base_url="http://127.0.0.1")

    def test_presentation_binds_a_deck_locks_mode_and_records_real_command_outcomes(self):
        self.login()
        self.get("/workspace")
        self.post("/workspace", role="Student")
        with (Path(__file__).parents[1] / "TriSense_AI_FYP_Defense_5_Slides_Revised.pptx").open("rb") as file:
            deck_id = storage.save_presentation(self.user["id"], "Session deck.pptx", file)
        self.post("/presentations", presentation=deck_id)
        with patch.object(web_app.time, "monotonic", return_value=web_app.time.monotonic()) as clock:
            self.assertEqual(self.post("/show", action="start", mode="voice").status_code, 200)
            deadline = clock.return_value + 15

            def finish_capture(*_args, **_kwargs):
                clock.return_value = deadline
                return object()

            with (patch.object(web_app.browser_biometrics, "capture_phrase", side_effect=finish_capture),
                  patch.object(web_app.browser_biometrics, "verify_speaker") as verify):
                response = self.post("/show", action="voice_check")
                self.assertEqual(response.status_code, 408)
                verify.assert_not_called()
            self.assertEqual(self.post("/show", action="voice_check").status_code, 408)
        with patch.object(web_app.browser_biometrics, "discover_devices",
                          return_value=([0], [(3, "Fixture input")])):
            readiness = self.post("/show", action="check_devices")
            self.assertEqual(readiness.status_code, 200)
            self.assertIn(b"Use Voice verification to test actual recording.", readiness.data)
            self.assertIn(b"Thumb and index pinch", readiness.data)
        self.assertEqual(storage.show_history(self.user["id"]), [])
        controller = Mock()
        controller.pause.return_value = "Paused"
        controller.end.return_value = "Ended"
        worker = Mock(side_effect=lambda show: show.stop.wait(5))
        with (patch("modules.browser_presentation.PresentationController", return_value=controller),
              patch.object(BrowserPresentation, "_gesture", autospec=True, side_effect=worker),
              patch.object(BrowserPresentation, "_voice", autospec=True) as voice):
            try:
                self.assertEqual(self.post("/show", action="start", mode="gesture").status_code, 303)
                self.assertEqual(self.get("/show").status_code, 200)
                current = self.get("/show/status").json
                identifier = current["id"]
                self.assertEqual(self.post("/show", action="start", mode="voice").status_code, 409)
                self.assertEqual(self.post("/show", action="confirm", show_id=identifier).status_code, 409)
                self.post("/show", action="pause", show_id=identifier)
                self.post("/show", action="end", show_id=identifier)
                controller.end.assert_not_called()
                self.assertEqual(self.post("/show", action="confirm", show_id=identifier).status_code, 303)
                self.assertIn(b"Session deck.pptx", self.get("/history").data)
                show = storage.show_details(self.user["id"], identifier)
                self.assertEqual((show["mode"], show["executed"], show["outcome"]), ("gesture", 2, "ended"))
                other = storage.create_user("Other account", True)
                self.assertIsNone(storage.show_details(other["id"], identifier, delete=True))
                self.assertEqual(storage.show_analytics(self.user["id"])[4:7], (1, 2, 0))
                self.assertEqual(self.get(f"/history/presentation/{identifier}").status_code, 200)
                self.assertEqual(self.post(f"/history/presentation/{identifier}").status_code, 303)
                self.assertEqual(self.get(f"/history/presentation/{identifier}").status_code, 404)
                controller.select_presentation.assert_called_once_with(
                    storage.DATABASE_DIR / "presentations" / f"{deck_id}.pptx")
                controller.start.assert_called_once()
                voice.assert_not_called()
            finally:
                self.app.extensions["stop_presentation"]()

    def test_all_srs_voice_phrases_and_slide_numbers_are_parsed(self):
        expected = {
            "start presentation": "start", "end presentation": "end", "pause": "pause",
            "resume": "resume", "next slide": "next", "previous slide": "previous",
            "zoom in": "zoom_in", "zoom out": "zoom_out", "go to slide 7": "goto:7",
            "go to slide one hundred and twenty-seven": "goto:127",
        }
        self.assertEqual({phrase: voice_command(phrase) for phrase in expected}, expected)
        self.assertIsNone(voice_command("go to slide nine two"))
        self.assertIsNone(voice_command("go to slide and nine"))
        self.assertIsNone(voice_command("please end presentation"))

    def test_voice_worker_checks_speaker_before_dispatch_and_uses_selected_device(self):
        controller = Mock()
        controller.slide_position.return_value = "1"
        user = dict(self.user, browser_microphone_index=7)
        with (Path(__file__).parents[1] / "TriSense_AI_FYP_Defense_5_Slides_Revised.pptx").open("rb") as file:
            deck_id = storage.save_presentation(user["id"], "Voice deck.pptx", file)
        from modules.biometric_evaluation import TrialRecorder, summarize

        recorder = TrialRecorder(source="synthetic", environment={"hardware": "fixture", "software": "fixture"})
        show = BrowserPresentation(user, "voice", storage.load_settings(), controller,
                                   evaluation_bind=recorder.bind)
        show.identifier = storage.begin_show(user["id"], deck_id, "Student", "voice")
        show.state = "running"
        show.status()

        def microphone():
            yield {"kind": "command", "action": "next", "audio": object()}
            recorder.arm(trial_id="voice-1", participant_id="fixture-1", category="voice_command",
                         condition="fixture", expected="next")
            yield {"kind": "command", "action": "previous", "audio": object(), "recognition_ms": 10,
                   "observation": recorder.bind()}
            recorder.finish()
            yield {"kind": "command", "action": None, "audio": object()}

        with (patch("modules.browser_presentation.VoiceCommandRecognizer") as audio,
              patch("modules.browser_presentation.SpeakerVerifier") as speaker):
            audio.return_value.listen.return_value = microphone()
            speaker.return_value.verify.side_effect = [{"status": "failed"}, {"status": "verified"}]
            show._run()
        self.assertEqual(audio.return_value.listen.call_args.kwargs["device"], 7)
        controller.next_slide.assert_not_called()
        controller.previous_slide.assert_called_once()
        controller.end.assert_called_once()
        self.assertTrue(show.stop.is_set())
        row = storage.show_details(user["id"], show.identifier)
        self.assertEqual((row["executed"], row["rejected"], row["discarded"]), (1, 1, 1))
        events = storage.show_commands(user["id"], show.identifier)
        self.assertIsNone(events[0][3])
        self.assertGreaterEqual(events[1][3], 0)
        self.assertIsNone(events[2][3])
        recorded = recorder.snapshot()["trials"][0]
        self.assertEqual((recorded["expected"], recorded["observed"]), ("next", "previous"))
        self.assertEqual((recorded["authorization"], recorded["execution"]), ("accept", "executed"))
        self.assertEqual(summarize(recorder.snapshot())["groups"][0]["accuracy"], 0)

    def test_gesture_worker_reports_unsupported_pose_without_a_powerpoint_command(self):
        controller = Mock()
        show = BrowserPresentation(self.user, "gesture", storage.load_settings(), controller)
        with (patch.object(show, "_probe", side_effect=[True, True, False]),
              patch("modules.browser_presentation.cv2.VideoCapture") as camera,
              patch("modules.browser_presentation.HandGestureRecognizer") as recognizer,
              patch("modules.browser_presentation.FaceAuthenticator"),
              patch("modules.browser_presentation.time.monotonic", side_effect=[10.0, 11.0])):
            camera.return_value.read.return_value = True, object()
            recognizer.return_value.process.return_value = {"phase": "idle", "action": None}
            show._gesture()
        self.assertEqual(show.feedback, "No supported gesture was detected.")
        self.assertEqual(controller.mock_calls, [])
        camera.return_value.release.assert_called_once()
        recognizer.return_value.close.assert_called_once()

    def test_history_survives_restart_and_does_not_count_failed_commands(self):
        with (Path(__file__).parents[1] / "TriSense_AI_FYP_Defense_5_Slides_Revised.pptx").open("rb") as file:
            deck_id = storage.save_presentation(self.user["id"], "Restart.pptx", file)
        identifier = storage.begin_show(self.user["id"], deck_id, "Employee", "gesture")
        storage.record_show_command(identifier, "next", "failed")
        storage.recover_shows()
        storage.recover_shows()
        row = storage.show_details(self.user["id"], identifier)
        self.assertEqual((row["outcome"], row["executed"], row["failed"]), ("interrupted", 0, 1))
        self.assertEqual(len(storage.show_history(self.user["id"])), 1)

    def test_populated_analytics_counts_only_owner_finished_sessions(self):
        with (Path(__file__).parents[1] / "TriSense_AI_FYP_Defense_5_Slides_Revised.pptx").open("rb") as file:
            deck = storage.save_presentation(self.user["id"], "Analytics fixture.pptx", file)
        user = self.user["id"]
        with patch.object(storage.time, "time", return_value=100):
            voice = storage.begin_show(user, deck, "Student", "voice")
            for outcome in ("executed", "rejected", "discarded", "failed"):
                storage.record_show_command(voice, "next", outcome)
        with patch.object(storage.time, "time", return_value=110):
            storage.finish_show(voice, "ended")
            gesture = storage.begin_show(user, deck, "Student", "gesture")
        with patch.object(storage.time, "time", return_value=140):
            storage.finish_show(gesture, "powerpoint_disconnected")
            storage.begin_show(user, deck, "Student", "voice")
        self.assertEqual(storage.show_analytics(user), (2, 40, 20, 1, 1, 1, 1, 1, 1))
        other = storage.create_user("Analytics isolation fixture", True)["id"]
        self.assertEqual(storage.show_analytics(other), (0,) * 9)

    def test_slideshow_interrupt_revokes_controls_and_allows_a_new_session(self):
        self.login()
        self.get("/workspace")
        self.post("/workspace", role="Student")
        with (Path(__file__).parents[1] / "TriSense_AI_FYP_Defense_5_Slides_Revised.pptx").open("rb") as file:
            deck_id = storage.save_presentation(self.user["id"], "Recovery deck.pptx", file)
        self.post("/presentations", presentation=deck_id)
        controller = Mock()
        controller.slide_position.side_effect = [RuntimeError("Slideshow closed"), "1"]
        workers = []
        launch = BrowserPresentation.launch

        def capture_worker(show, deck_id, role):
            workers.append(show)
            launch(show, deck_id, role)

        with (patch.object(BrowserPresentation, "launch", capture_worker),
              patch("modules.browser_presentation.PresentationController", return_value=controller),
              patch("modules.browser_presentation.cv2.VideoCapture") as camera,
              patch("modules.browser_presentation.HandGestureRecognizer") as recognizer,
              patch("modules.browser_presentation.FaceAuthenticator")):
            recognizer.return_value.process.return_value = {"phase": "idle", "action": None}
            def read_frame():
                workers[-1].stop.wait(0.05)
                return True, object()
            camera.return_value.read.side_effect = read_frame
            try:
                self.assertEqual(self.post("/show", action="start", mode="gesture").status_code, 303)
                first = workers[0]
                first.worker.join(timeout=3)
                self.assertFalse(first.worker.is_alive())
                camera.return_value.release.assert_called_once()
                self.assertTrue(first.stop.is_set())
                status = self.get("/show/status").json
                self.assertEqual(status["state"], "powerpoint_disconnected")
                self.assertIsNone(status["slide"])
                self.assertIn(b"powerpoint disconnected", self.get("/show").data)
                self.assertEqual(self.post("/show", action="pause", show_id=first.identifier).status_code, 409)
                controller.pause.assert_not_called()
                controller.end.assert_not_called()
                self.assertEqual(len(storage.show_history(self.user["id"])), 1)
                self.assertEqual(storage.show_details(self.user["id"], first.identifier)["outcome"],
                                 "powerpoint_disconnected")
                self.assertEqual(self.post("/show/setup").status_code, 303)
                self.assertEqual(self.post("/show", action="start", mode="gesture").status_code, 303)
                self.assertNotEqual(workers[1].identifier, first.identifier)
                workers[1].close("ended")
                self.assertEqual(len(storage.show_history(self.user["id"])), 2)
            finally:
                self.app.extensions["stop_presentation"]()

    def login(self):
        self.get("/entry/login")
        self.assertEqual(self.post("/entry/login", name="TEST PRESENTER").status_code, 303)
        self.get("/capture/face")
        with patch.object(web_app.browser_biometrics, "capture_face", return_value=[object()]):
            self.assertEqual(self.post("/capture/face").location, "/capture/voice")
        response = self.get("/capture/voice")
        self.assertRegex(response.get_data(as_text=True), r"When recording starts, say: \w+ \w+ \w+ \w+")
        with (patch.object(web_app.browser_biometrics, "capture_phrase", return_value=object()),
              patch.object(web_app.browser_biometrics, "verify_speaker", return_value=True)):
            return self.post("/capture/voice")

    def test_loopback_host_and_csrf_are_enforced(self):
        self.assertIn(b"Start Presentation", self.get("/").data)
        self.assertEqual(self.get("/", environ_base={"REMOTE_ADDR": "192.0.2.1"}).status_code, 403)
        self.assertEqual(self.client.get("/", base_url="http://untrusted.example").status_code, 400)
        self.assertEqual(self.client.post("/entry/login", base_url="http://127.0.0.1").status_code, 403)
        self.assertEqual(self.get("/workspace").status_code, 403)

    def test_protected_routes_require_a_valid_session_and_selected_role(self):
        requests = {
            "GET": ("/presentations", "/show", "/show/status", "/history",
                    "/history/presentation/missing", "/history/missing", "/analytics",
                    "/settings", "/profile", "/profile/delete",
                    "/export/saved/missing/txt", "/tools/lecture-notes"),
            "POST": ("/presentations", "/show", "/show/setup", "/history/presentation/missing",
                     "/history/missing", "/settings", "/profile", "/profile/delete",
                     "/tools/lecture-notes"),
        }

        def assert_denied(state):
            for method, paths in requests.items():
                for path in paths:
                    with self.subTest(state=state, method=method, path=path):
                        response = self.get(path) if method == "GET" else self.post(path)
                        self.assertEqual(response.status_code, 403)

        self.get("/entry/login")  # Set CSRF so POST exercises the authorization gate.
        assert_denied("anonymous")
        self.login()
        self.assertEqual(self.get("/workspace").status_code, 200)
        assert_denied("role not selected")
        self.assertEqual(self.post("/workspace", role="Student").status_code, 303)
        self.assertEqual(self.get("/profile").status_code, 200)
        foreign_tool = next(slug for slug, tool in web_app.role_tools.TOOLS.items()
                            if tool.role != "Student")
        self.assertEqual(self.get(f"/tools/{foreign_tool}").status_code, 404)
        with patch.object(storage, "BROWSER_ROLES", ("Manager",)):
            assert_denied("invalid selected role")
        with patch.object(web_app.time, "monotonic", return_value=10**12):
            assert_denied("expired session")
        self.login()
        self.get("/workspace")
        self.post("/workspace", role="Student")
        storage.update_user(self.user["id"], disabled_at=1)
        self.assertEqual(self.get("/profile").status_code, 403)
        self.assertEqual(self.get("/show/status").status_code, 403)

    def test_landing_offers_both_entry_choices_only_before_sign_in(self):
        landing = self.get("/").data
        self.assertIn(b'<dialog id="entry-choice"', landing)
        for mode in ("signup", "login"):
            self.assertIn(f'formaction="/entry/{mode}"'.encode(), landing)
            self.assertEqual(self.get(f"/entry/{mode}").status_code, 200)
        self.login()
        self.assertNotIn(b'<dialog id="entry-choice"', self.get("/").data)

    def test_delete_requires_confirmation_and_fresh_biometrics_then_purges_at_30_days(self):
        self.login()
        self.get("/workspace")
        self.post("/workspace", role="Student")
        self.assertEqual(self.post("/profile/delete").status_code, 200)
        self.assertEqual(self.get("/capture/face").status_code, 403)
        self.assertEqual(self.post("/profile/delete", confirm="on").status_code, 303)
        self.assertEqual(self.get("/capture/voice").status_code, 403)
        with patch.object(web_app.browser_biometrics, "capture_face", return_value=[object()]):
            self.assertEqual(self.post("/capture/face").location, "/capture/voice")
        with (patch.object(web_app.browser_biometrics, "capture_phrase", return_value=object()),
              patch.object(web_app.browser_biometrics, "verify_speaker", return_value=False)):
            self.assertEqual(self.post("/capture/voice").status_code, 403)
        self.assertNotIn("disabled_at", storage.get_user(self.user["id"]))
        self.post("/profile/delete", confirm="on")
        with patch.object(web_app.browser_biometrics, "capture_face", return_value=[object()]):
            self.post("/capture/face")
        with (patch.object(web_app.browser_biometrics, "capture_phrase", return_value=object()),
              patch.object(web_app.browser_biometrics, "verify_speaker", return_value=True)):
            self.assertIn(b"Account disabled", self.post("/capture/voice").data)
        self.assertEqual(self.get("/workspace").status_code, 403)
        self.get("/entry/login")
        self.assertEqual(self.post("/entry/login", name=self.user["name"]).status_code, 403)
        user = storage.get_user(self.user["id"])
        face = storage.user_face_path(user["id"])
        face.write_bytes(b"fixture")
        storage._write_json(storage.USERS_FILE, {"users": [self.user]})
        deadline = user["disabled_at"] + storage.ACCOUNT_RETENTION_SECONDS
        self.assertEqual(storage.purge_disabled_presenters(now=deadline - 1), 0)
        self.assertTrue(face.is_file())
        self.assertEqual(storage.purge_disabled_presenters(now=deadline), 1)
        self.assertFalse(face.exists())
        self.assertIsNone(storage.get_user(user["id"]))
        self.assertEqual(storage._read_json(storage.USERS_FILE, {})["users"], [])
        with storage._presenter_reader() as connection:
            self.assertEqual(connection.execute("SELECT COUNT(*) FROM activity_log").fetchone(), (0,))

    def test_unknown_login_audit_does_not_store_submitted_name(self):
        self.get("/entry/login")
        self.assertEqual(self.post("/entry/login", name="Unknown personal text").status_code, 400)
        with storage._presenter_reader() as connection:
            self.assertEqual(connection.execute("SELECT user_id, event FROM activity_log").fetchall(),
                             [("", "login_unknown_account")])

    def test_analytics_show_only_owner_events_and_exclude_unknown_account_activity(self):
        storage.record_login_outcome(self.user["id"], False)
        other = storage.create_user("Other account", True)
        storage.record_login_outcome(other["id"], False)
        storage.record_unknown_login()
        self.login()
        self.get("/workspace")
        self.assertEqual(self.get("/analytics").status_code, 403)
        self.post("/workspace", role="Manager")
        body = self.get(f"/analytics?user_id={other['id']}").get_data(as_text=True)
        self.assertIn("Failed login attempts: <strong>1</strong>", body)
        self.assertEqual(body.count("Login failed"), 1)
        self.assertNotIn("Login unknown account", body)
        self.assertEqual(self.get("/analytics?page=0").status_code, 400)

    def test_role_tool_requires_explicit_generation_and_keeps_result_private(self):
        self.login()
        self.get("/workspace")
        self.post("/workspace", role="Student")
        self.assertEqual(self.get("/tools/meeting-agenda").status_code, 404)
        with patch.object(web_app.role_tools, "generate", return_value="Fixture notes <private>") as generate:
            form = self.get("/tools/study-notes").get_data(as_text=True)
            nonce = re.search(r'name="nonce" value="([^"]+)"', form)[1]
            generate.assert_not_called()
            self.assertEqual(self.post("/tools/study-notes", action="generate",
                                       nonce=nonce, content="Lecture material").status_code, 303)
            self.assertEqual(self.post("/tools/study-notes", action="generate",
                                       nonce=nonce, content="Lecture material").status_code, 409)
            generate.assert_called_once()
            self.assertIn("Lecture material", generate.call_args.args[0])
            self.assertIn(b"Fixture notes &lt;private&gt;", self.get("/tools/study-notes").data)
            self.assertEqual(self.post("/tools/study-notes", action="save").status_code, 303)
        result_id, _ = storage.saved_tool_results(self.user["id"])[0]
        for extension, signature in (("pdf", b"%PDF"), ("docx", b"PK"), ("txt", b"AI Study Notes")):
            download = self.get(f"/export/saved/{result_id}/{extension}")
            self.assertEqual(download.status_code, 200)
            self.assertTrue(download.data.startswith(signature))
            download.close()
        other = storage.create_user("Other account", True)
        self.assertIsNone(storage.get_tool_result(other["id"], result_id))
        self.assertFalse(storage.delete_tool_result(other["id"], result_id))
        self.assertEqual(self.post(f"/history/{result_id}").status_code, 303)
        self.assertIsNone(storage.get_tool_result(self.user["id"], result_id))

    def test_provider_wait_does_not_block_analytics_and_logout_discards_result(self):
        self.login()
        self.get("/workspace")
        self.post("/workspace", role="Student")
        form = self.get("/tools/study-notes").get_data(as_text=True)
        nonce = re.search(r'name="nonce" value="([^"]+)"', form)[1]

        def waiting_for_result(*_args):
            self.assertEqual(self.get("/analytics").status_code, 200)
            self.assertEqual(self.post("/logout").status_code, 303)
            return "Discard this result."

        with patch.object(web_app.role_tools, "generate", side_effect=waiting_for_result):
            self.assertEqual(self.post("/tools/study-notes", action="generate",
                                       nonce=nonce, content="Course notes").status_code, 403)
        self.assertEqual(storage.saved_tool_results(self.user["id"]), [])
        self.assertEqual(self.get("/tools/study-notes").status_code, 403)

    def test_capture_device_selection_requires_discovery_and_applies_to_next_sign_in(self):
        self.login()
        self.get("/workspace")
        self.post("/workspace", role="Employee")
        self.assertEqual(self.post("/settings", action="devices", camera="1", microphone="2").status_code, 400)
        with patch.object(web_app.browser_biometrics, "discover_devices",
                          return_value=([1], [(2, "Test microphone")])):
            self.assertEqual(self.post("/settings", action="discover").status_code, 303)
        self.assertIn(b"Test microphone", self.get("/settings").data)
        self.assertEqual(self.post("/settings", action="devices", camera="1", microphone="2").status_code, 303)
        self.post("/logout")
        self.get("/entry/login")
        self.post("/entry/login", name=self.user["name"])
        self.get("/capture/face")
        with patch.object(web_app.browser_biometrics, "capture_face", return_value=[object()]) as capture:
            self.post("/capture/face")
        self.assertEqual(capture.call_args.args[0]["camera_index"], 1)
        self.assertEqual(capture.call_args.args[0]["microphone_index"], 2)

    def test_release_does_not_issue_administrator_recovery_approvals(self):
        with patch.object(profile_recovery, "issue_approval") as issue:
            with self.assertRaisesRegex(SystemExit, "unavailable in the SRS release"):
                profile_recovery.main()
        issue.assert_not_called()

    def test_login_role_selection_and_logout_do_not_authorize_another_client(self):
        self.assertEqual(self.login().location, "/workspace")
        response = self.get("/workspace")
        self.assertIn(b"Teacher/Professor", response.data)
        self.assertNotIn(b"<h1>Student</h1>", response.data)
        self.assertEqual(self.get("/settings").status_code, 403)
        self.assertEqual(self.post("/workspace", role="Admin").status_code, 400)
        self.assertEqual(self.post("/workspace", role="Student").status_code, 303)
        self.assertIn(b"<h1>Student</h1>", self.get("/workspace").data)
        self.assertEqual(self.post("/settings", minutes="120").status_code, 400)
        self.assertEqual(self.post("/settings", minutes="5").status_code, 303)
        self.assertEqual(storage.get_user(self.user["id"])["browser_timeout_minutes"], 5)
        other_user = storage.create_user("Another user", True)
        self.assertEqual(self.post("/profile", name="another user").status_code, 400)
        self.assertEqual(self.post("/profile", name="New presenter", user_id=other_user["id"]).status_code, 303)
        self.assertEqual(storage.get_user(other_user["id"])["name"], "Another user")
        self.assertEqual(storage.get_user(self.user["id"])["name"], "New presenter")
        with storage._presenter_reader() as connection:
            self.assertEqual(connection.execute("SELECT user_id, event FROM activity_log ORDER BY rowid").fetchall(),
                             [(self.user["id"], "login_succeeded"), (self.user["id"], "display_name_changed")])
        other = self.app.test_client()
        self.assertEqual(other.get("/workspace", base_url="http://127.0.0.1").status_code, 403)
        self.assertEqual(self.post("/logout").status_code, 303)
        self.assertEqual(self.get("/workspace").status_code, 403)

    def test_existing_storage_lockout_blocks_browser_and_browser_mismatch_counts(self):
        for _ in range(2):
            self.assertEqual(storage.record_login_outcome(self.user["id"], False), 0)
        self.get("/entry/login")
        self.post("/entry/login", name=self.user["name"])
        self.get("/capture/face")
        with patch.object(web_app.browser_biometrics, "capture_face", return_value=None):
            self.assertEqual(self.post("/capture/face").status_code, 429)
        self.assertGreater(storage.login_lock_remaining(storage.get_user(self.user["id"])), 290)
        self.client = web_app.create_app().test_client()
        self.get("/entry/login")
        self.assertEqual(self.post("/entry/login", name=self.user["name"]).status_code, 429)

    def test_face_enrollment_round_trip_uses_the_selected_accounts_template(self):
        generator = np.random.default_rng(12)
        face = generator.integers(0, 256, (200, 200, 3), dtype=np.uint8)
        other_face = np.zeros_like(face)
        boxes = [(0, 0, 200, 200)]
        other = storage.create_user("Other presenter", True)
        enrollment = FaceAuthenticator()
        with patch.object(enrollment, "detect_face_boxes", return_value=boxes):
            enrollment.enroll(self.user["id"], [face], samples_required=1)
            enrollment.enroll(other["id"], [other_face], samples_required=1)
        storage.update_user(other["id"], face_enrolled=True)

        login = FaceAuthenticator()
        self.assertEqual(login.recognize(face, self.user["id"], boxes=boxes)["user_id"], self.user["id"])
        self.assertEqual(login.recognize(face, other["id"], boxes=boxes)["status"], "failed")
        self.assertEqual(login.recognize(other_face, other["id"], boxes=boxes)["user_id"], other["id"])

    def test_face_mismatches_offer_retry_until_existing_lockout(self):
        self.get("/entry/login")
        self.post("/entry/login", name=self.user["name"])
        with patch.object(web_app.browser_biometrics, "capture_face", return_value=None):
            for _ in range(2):
                response = self.post("/capture/face")
                self.assertEqual(response.status_code, 403)
                self.assertIn(b"You can retry or cancel.", response.data)
                self.assertIn(b"Signing in as Test presenter.", response.data)
                self.assertIn(b'data-preview="/capture-preview"', response.data)
            self.assertEqual(self.post("/capture/face").status_code, 429)

    def test_role_cooldown_is_persisted_without_changing_desktop_role(self):
        user_id = self.user["id"]
        storage.update_user(user_id, role="Desktop role")
        for role in ("Student", "Student", "Employee", "Manager", "Teacher/Professor"):
            self.assertEqual(storage.select_browser_role(user_id, role, now=100), 0)
        self.assertEqual(storage.select_browser_role(user_id, "Student", now=399), 1)
        self.assertEqual(storage.select_browser_role(user_id, "Student", now=400), 0)
        self.assertEqual(storage.get_user(user_id)["role"], "Desktop role")

    def test_profile_offers_role_change_and_enforces_cooldown(self):
        self.login()
        self.get("/workspace")
        self.post("/workspace", role="Student")
        profile = self.get("/profile").data
        self.assertIn(b'action="/workspace"', profile)
        self.assertIn(b'<option selected>Student</option>', profile)
        for role in ("Employee", "Manager", "Teacher/Professor"):
            self.assertEqual(self.post("/workspace", role=role).status_code, 303)
        self.assertEqual(self.post("/workspace", role="Student").status_code, 409)
        self.assertEqual(storage.get_user(self.user["id"])["browser_role"], "Teacher/Professor")
        _, events = storage.presenter_activity(self.user["id"])
        self.assertEqual([detail for _, event, detail in events if event == "role_changed"],
                         ["Teacher/Professor", "Manager", "Employee"])

    def test_cancelled_signup_discards_captured_work_and_never_publishes_a_profile(self):
        self.get("/entry/signup")
        self.assertEqual(self.post("/entry/signup", name="New account").status_code, 400)
        self.assertEqual(self.post("/entry/signup", name="New account", consent="on").status_code, 303)
        self.get("/capture/face")
        with patch.object(web_app.browser_biometrics, "capture_face", return_value=[object()]):
            self.assertEqual(self.post("/capture/face").location, "/capture/voice")
        self.get("/capture/voice")
        self.assertEqual(self.post("/cancel").status_code, 303)
        self.assertEqual(self.get("/capture/voice").status_code, 403)
        self.assertEqual([user["id"] for user in storage.list_users(include_drafts=True)], [self.user["id"]])

    def test_signup_publishes_only_after_face_and_three_accepted_recordings(self):
        self.get("/entry/signup")
        self.post("/entry/signup", name="New account", consent="on")
        self.get("/capture/face")
        with patch.object(web_app.browser_biometrics, "capture_face", return_value=[object()]):
            self.assertEqual(self.post("/capture/face").location, "/capture/voice")
        self.get("/capture/voice")
        with (patch.object(web_app.browser_biometrics, "capture_phrase", return_value=object()),
              patch.object(web_app.FaceAuthenticator, "enroll") as face,
              patch.object(web_app.SpeakerVerifier, "enroll") as voice):
            for _ in range(2):
                self.assertEqual(self.post("/capture/voice").location, "/capture/voice")
                self.assertEqual(len(storage.list_users()), 1)
            self.assertEqual(self.post("/capture/voice").location, "/capture/confirm")
            self.assertEqual(len(storage.list_users()), 1)
            face.assert_not_called()
            voice.assert_not_called()
            self.assertIn(b"Confirm registration", self.get("/capture/confirm").data)
            self.assertIn(b"Profile created", self.post("/capture/confirm").data)
            self.assertEqual(self.post("/capture/confirm").status_code, 403)
            face.assert_called_once()
            voice.assert_called_once()
            self.assertEqual(len(voice.call_args.args[1]), 3)
        new = next(user for user in storage.list_users() if user["name"] == "New account")
        self.assertTrue(new["face_enrolled"] and new["voice_enrolled"])

    def test_synthetic_registration_persists_then_logs_in_and_rejects_duplicate(self):
        storage.delete_user(self.user["id"])
        face = np.random.default_rng(12).integers(0, 256, (200, 200, 3), dtype=np.uint8)
        boxes = [(0, 0, 200, 200)]
        audio = np.ones(32000, dtype=np.float32)
        settings = storage.load_settings()
        samples = settings["face_samples_required"]

        def stage_registration(name, frames):
            self.get("/entry/signup")
            self.assertEqual(self.post("/entry/signup", name=name, consent="on").status_code, 303)
            with patch.object(web_app.browser_biometrics, "capture_face", return_value=frames):
                self.assertEqual(self.post("/capture/face", camera="2").location, "/capture/voice")
            for _ in range(3):
                response = self.post("/capture/voice")
            self.assertEqual(response.location, "/capture/confirm")

        def verify_face(_settings, _direction, count, presenter_id, preview, deadline):
            result = FaceAuthenticator().recognize(face, presenter_id, boxes=boxes)
            return [face] if result["status"] == "verified" else None

        with (patch.object(web_app.browser_biometrics, "capture_phrase", return_value=audio),
              patch.object(web_app.SpeakerVerifier, "embed", return_value=np.array([1, 0], dtype=np.float32)),
              patch.object(FaceAuthenticator, "detect_face_boxes", return_value=boxes)):
            stage_registration("Persistent presenter", [face] * samples)
            self.assertIn(b"Profile created", self.post("/capture/confirm").data)
            user, = storage.list_users()
            user_id = user["id"]
            storage.update_user(user_id, browser_timeout_minutes=30)
            restart_check = """
import sys
from pathlib import Path

sys.path.insert(0, sys.argv[1])
from modules import storage
from web_app import create_app

storage.DATABASE_DIR = Path.cwd()
storage.USERS_FILE = Path.cwd() / 'users.json'
storage.SETTINGS_FILE = Path.cwd() / 'settings.json'
storage.FACE_DIR = Path.cwd() / 'faces'
storage.VOICE_DIR = Path.cwd() / 'voices'
storage.MODEL_DIR = Path.cwd() / 'models'
account, = storage.list_users()
assert account['id'] == sys.argv[2]
for modality in ('face', 'voice'):
    storage.validate_biometric_references(modality, presenter_id=account['id'])
client = create_app().test_client()
base = 'http://127.0.0.1'
assert client.get('/entry/login', base_url=base).status_code == 200
with client.session_transaction(base_url=base) as session:
    csrf = session['csrf']
reply = client.post('/entry/login', data={'csrf': csrf, 'name': account['name']}, base_url=base)
assert reply.location == '/capture/face'
"""
            child = subprocess.run(
                [sys.executable, "-c", restart_check, str(Path(__file__).resolve().parents[1]), user_id],
                cwd=storage.DATABASE_DIR, capture_output=True, text=True, timeout=30,
            )
            self.assertEqual(child.returncode, 0, child.stderr)
            self.client = web_app.create_app().test_client()
            reloaded, = storage.list_users()
            self.assertEqual(reloaded["id"], user_id)
            self.assertEqual(reloaded["browser_timeout_minutes"], 30)
            self.assertEqual(reloaded["browser_camera_index"], 2)
            for modality in ("face", "voice"):
                storage.validate_biometric_references(modality, presenter_id=user_id)
            self.get("/entry/login")
            self.assertEqual(self.post("/entry/login", name=" PERSISTENT PRESENTER ").status_code, 303)
            with patch.object(web_app.browser_biometrics, "capture_face", side_effect=verify_face):
                self.assertEqual(self.post("/capture/face").location, "/capture/voice")
            self.assertEqual(self.post("/capture/voice").location, "/workspace")
            self.get("/workspace")
            self.post("/logout")
            self.get("/entry/signup")
            same_name = self.post("/entry/signup", name="persistent presenter", consent="on")
            self.assertIn(b'Continue to login', same_name.data)
            stage_registration("Changed name", [face] * samples)
            self.assertEqual(self.post("/capture/confirm").status_code, 409)
            # A distinct face reaches voice enrollment, where the duplicate speaker
            # must reject the draft and remove its already-written face template.
            stage_registration("Voice duplicate", [np.zeros_like(face)] * samples)
            self.assertEqual(self.post("/capture/confirm").status_code, 409)
            self.assertEqual([row["id"] for row in storage.list_users(include_drafts=True)], [user_id])
            self.assertEqual(list(storage.FACE_DIR.glob("*.yml")), [storage.user_face_path(user_id)])
            self.assertEqual(list(storage.VOICE_DIR.glob("*.npy")), [storage.user_voice_path(user_id)])

    def test_existing_incompatible_voice_template_blocks_duplicate_check(self):
        path = storage.user_voice_path(self.user["id"])
        verifier = web_app.SpeakerVerifier()
        for malformed in (None, np.ones(3), np.array([np.nan, 1]), np.zeros(2)):
            with self.subTest(malformed=malformed):
                if malformed is not None:
                    np.save(path, malformed)
                with self.assertRaises(storage.BiometricTemplateError):
                    verifier._find_duplicate_profile(np.array([1, 0], dtype=np.float32))

    def test_mismatched_sqlite_face_reference_blocks_login_and_duplicate_check(self):
        face = np.zeros((200, 200, 3), dtype=np.uint8)
        matcher = FaceAuthenticator()
        boxes = [(0, 0, 200, 200)]
        with patch.object(matcher, "detect_face_boxes", return_value=boxes):
            matcher.enroll(self.user["id"], [face], samples_required=1)
        with storage._presenter_database() as connection:
            connection.execute("UPDATE presenters SET face_template = ? WHERE id = ?",
                               (str(storage.FACE_DIR / "incorrect.yml"), self.user["id"]))
        with self.assertRaises(storage.BiometricTemplateError):
            matcher.recognize(face, self.user["id"], boxes=boxes)
        with self.assertRaises(storage.BiometricTemplateError):
            matcher._find_duplicate_samples(matcher.extract_faces(face, boxes))

    def test_two_synthetic_confirmations_publish_at_most_one_account(self):
        storage.delete_user(self.user["id"])
        image = np.zeros((200, 200, 3), dtype=np.uint8)
        frames = [image] * storage.load_settings()["face_samples_required"]
        recordings = np.ones(32000, dtype=np.float32)
        gate = Barrier(2, timeout=5)

        def confirm(client, csrf):
            gate.wait()
            return client.post("/capture/confirm", data={"csrf": csrf},
                               base_url="http://127.0.0.1").status_code

        pending = []
        with (patch.object(web_app.browser_biometrics, "capture_face", return_value=frames),
              patch.object(web_app.browser_biometrics, "capture_phrase", return_value=recordings),
              patch.object(FaceAuthenticator, "detect_face_boxes", return_value=[(0, 0, 200, 200)]),
              patch.object(web_app.SpeakerVerifier, "embed", return_value=np.array([1, 0], dtype=np.float32))):
            for name in ("Concurrent first", "Concurrent second"):
                self.client = web_app.create_app().test_client()
                self.get("/entry/signup")
                self.assertEqual(self.post("/entry/signup", name=name, consent="on").status_code, 303)
                self.assertEqual(self.post("/capture/face").location, "/capture/voice")
                for _ in range(3):
                    response = self.post("/capture/voice")
                self.assertEqual(response.location, "/capture/confirm")
                with self.client.session_transaction(base_url="http://127.0.0.1") as session:
                    pending.append((self.client, session["csrf"]))
            with ThreadPoolExecutor(max_workers=2) as workers:
                requests = [workers.submit(confirm, client, csrf) for client, csrf in pending]
                self.assertEqual(sorted(request.result(timeout=10) for request in requests), [200, 409])
        account, = storage.list_users(include_drafts=True)
        self.assertFalse(account["enrollment_draft"])
        for modality in ("face", "voice"):
            storage.validate_biometric_references(modality, presenter_id=account["id"])

    def test_logout_after_inactivity_invalidates_browser_session(self):
        with patch.object(web_app.time, "monotonic", return_value=100):
            self.assertEqual(self.login().status_code, 303)
        with patch.object(web_app.time, "monotonic", return_value=1000):
            self.assertEqual(self.get("/workspace").status_code, 403)

    def test_upload_selection_and_account_deletion_keep_presentations_private(self):
        self.login()
        self.get("/workspace")
        self.assertEqual(self.post("/workspace", role="Student").status_code, 303)
        self.assertEqual(self.post("/presentations", file=(BytesIO(b"broken"), "broken.pptx")).status_code, 400)
        self.assertEqual(self.post("/presentations", file=(BytesIO(b"x"), "document.pdf")).status_code, 400)
        fixture = Path(__file__).resolve().parents[1] / "TriSense_AI_FYP_Defense_5_Slides_Revised.pptx"
        with fixture.open("rb") as file:
            other = storage.create_user("Another person", True)
            private_id = storage.save_presentation(other["id"], "private.pptx", file)
        with fixture.open("rb") as file:
            self.assertEqual(self.post("/presentations", file=(file, "selected.pptx")).status_code, 303)
        entries = storage.list_presentations(self.user["id"])
        self.assertEqual(len(entries), 1)
        self.assertEqual(self.post("/presentations", presentation=private_id).status_code, 404)
        self.assertNotIn(b"private.pptx", self.get("/presentations").data)
        self.assertEqual(self.post("/presentations", presentation=entries[0][0]).status_code, 303)
        self.assertIn(b"<strong>Selected</strong>", self.get("/presentations").data)
        self.assertTrue(storage.delete_user(self.user["id"]))
        directory = storage.DATABASE_DIR / "presentations"
        self.assertFalse((directory / f"{entries[0][0]}.pptx").exists())
        self.assertTrue((directory / f"{private_id}.pptx").exists())
        self.assertEqual(self.get("/presentations").status_code, 403)
