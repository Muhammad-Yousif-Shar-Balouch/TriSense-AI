import json
import tempfile
import threading
import sys
import time
import types
import unittest
from pathlib import Path
from unittest.mock import patch

from modules.authentication_pipeline import (
    AuthenticationPipeline,
    AuthenticationResult,
    evaluate_liveness,
    format_authentication_attempt,
    format_duplicate_enrollment,
    gesture_matches_authenticated_presenter,
    is_authenticated_user,
)
from modules.hand_gesture import GestureDebouncer, classify_hand_landmarks
from modules.face_authentication import FaceAuthenticator
from modules.permission_manager import PermissionManager
from modules.presentation_control import (
    PowerPointUnavailableError,
    PresentationController,
)
from modules.storage import (
    DuplicateEnrollmentError,
    clear_registered_presenters,
    create_user,
    load_permissions,
)
from modules.voice_identification import (
    MIN_COMMAND_SPEECH_SECONDS,
    SpeakerVerifier,
    has_current_voice_template,
    has_voiced_content,
    trim_recording_silence,
)
from modules.voice_commands import (
    MAX_COMMAND_AUDIO_SECONDS,
    VoiceCommandRecognizer,
    resolve_command,
)


class PermissionAndPipelineTests(unittest.TestCase):
    def test_public_attempt_output_format_is_fail_closed(self):
        unknown = format_authentication_attempt(
            {"status": "failed", "name": None},
            None,
        )
        self.assertEqual(unknown, "NOT REGISTERED")
        self.assertEqual(
            format_authentication_attempt(
                {"status": "verified", "name": "Presenter", "user_id": "face"},
                {"status": "verified", "user_id": "voice"},
            ),
            "VERIFICATION FAILED (retry)",
        )
        self.assertEqual(
            format_authentication_attempt(
                {"status": "verified", "name": "Presenter", "user_id": "same"},
                {"status": "verified", "user_id": "same"},
            ),
            "VERIFIED (Presenter)",
        )
        self.assertIn("already registered", str(DuplicateEnrollmentError()))
        self.assertEqual(
            format_duplicate_enrollment(),
            "This person is already registered. "
            "Multiple registrations for the same face or voice are not allowed.",
        )

    def test_liveness_requires_all_challenge_checks(self):
        self.assertTrue(evaluate_liveness(True, True, True, 0.95))
        self.assertFalse(evaluate_liveness(True, False, True, 0.95))
        self.assertFalse(evaluate_liveness(True, True, True, 0.84))

    def test_voice_template_version_requires_reenrollment_after_preprocessing_change(self):
        self.assertFalse(has_current_voice_template({"voice_template_version": 2}))
        self.assertTrue(has_current_voice_template({"voice_template_version": 3}))
        self.assertTrue(has_current_voice_template({"voice_template_version": 4}))

    def test_face_authentication_targets_the_selected_profile(self):
        class FaceStub:
            def recognize(self, frame, user_id=None):
                return {"status": "verified", "user_id": user_id}

        pipeline = AuthenticationPipeline(FaceStub(), object())
        result = pipeline.verify_face("camera-frame", user_id="selected-profile")
        self.assertEqual(result["status"], "verified")
        self.assertEqual(result["user_id"], "selected-profile")

    def test_domain_and_role_permissions_are_loaded(self):
        manager = PermissionManager(
            {
                "University": {
                    "Student": {
                        "gestures": ["start"],
                        "voice_commands": ["pause"],
                    }
                }
            }
        )
        self.assertEqual(manager.roles("University"), ["Student"])
        self.assertTrue(manager.allows("University", "Student", "gestures", "start"))
        self.assertFalse(manager.allows("University", "Student", "gestures", "pause"))
        self.assertTrue(manager.allows("University", "Student", "voice_commands", "pause"))

    def test_access_requires_both_biometrics(self):
        self.assertFalse(AuthenticationPipeline.grant_access(False, False))
        self.assertFalse(AuthenticationPipeline.grant_access(True, False))
        self.assertFalse(AuthenticationPipeline.grant_access(False, True))
        self.assertTrue(AuthenticationPipeline.grant_access(True, True))

    def test_control_access_is_bound_to_the_fully_authenticated_selected_user(self):
        auth_result = AuthenticationResult(
            face_status="Verified",
            voice_status="Verified",
            overall_status="Authorized",
            user_id="selected-profile",
        )
        selected_user = {"id": "selected-profile"}
        other_user = {"id": "other-profile"}
        self.assertTrue(is_authenticated_user(auth_result, selected_user))
        self.assertFalse(is_authenticated_user(auth_result, other_user))
        self.assertFalse(
            is_authenticated_user(
                AuthenticationResult(
                    face_status="Verified",
                    voice_status="Failed",
                    overall_status="Access Denied",
                    user_id="selected-profile",
                ),
                selected_user,
            )
        )

    def test_gesture_requires_selected_face_and_single_nearby_hand(self):
        auth_result = AuthenticationResult(
            face_status="Verified",
            voice_status="Verified",
            overall_status="Authorized",
            user_id="selected-profile",
        )
        user = {"id": "selected-profile"}
        face_match = {"status": "verified", "user_id": "selected-profile"}
        arguments = (
            auth_result,
            user,
            face_match,
            1,
            1,
            (60, 20, 40, 50),
            (0.4, 0.4),
            (200, 200),
        )
        self.assertTrue(gesture_matches_authenticated_presenter(*arguments))
        self.assertFalse(
            gesture_matches_authenticated_presenter(
                *arguments[:2],
                {"status": "verified", "user_id": "other-profile"},
                *arguments[3:],
            )
        )
        self.assertFalse(
            gesture_matches_authenticated_presenter(
                *arguments[:3], 2, *arguments[4:]
            )
        )
        self.assertFalse(
            gesture_matches_authenticated_presenter(
                *arguments[:4], 2, *arguments[5:]
            )
        )
        self.assertFalse(
            gesture_matches_authenticated_presenter(
                *arguments[:6], (0.95, 0.4), *arguments[7:]
            )
        )

    def test_gesture_control_can_work_without_per_action_face_identity(self):
        auth_result = AuthenticationResult(
            face_status="Verified",
            voice_status="Verified",
            overall_status="Authorized",
            user_id="selected-profile",
        )
        user = {"id": "selected-profile"}
        self.assertTrue(
            gesture_matches_authenticated_presenter(
                auth_result,
                user,
                {"status": "present"},
                1,
                1,
                None,
                (0.95, 0.4),
                (200, 200),
                require_identity=False,
                require_hand_near_face=False,
            )
        )

    def test_command_speaker_verification_uses_the_selected_profile(self):
        class SpeakerVerifierStub:
            def __init__(self):
                self.user_id = None
                self.minimum_duration_seconds = None

            def verify(self, user_id, _audio, minimum_duration_seconds=2.0):
                self.user_id = user_id
                self.minimum_duration_seconds = minimum_duration_seconds
                return {"status": "verified"}

        verifier = SpeakerVerifierStub()
        pipeline = AuthenticationPipeline(None, verifier)
        result = pipeline.verify_voice(
            "selected-profile",
            "command-audio",
            minimum_duration_seconds=MIN_COMMAND_SPEECH_SECONDS,
        )
        self.assertEqual(verifier.user_id, "selected-profile")
        self.assertEqual(
            verifier.minimum_duration_seconds,
            MIN_COMMAND_SPEECH_SECONDS,
        )
        self.assertEqual(result["status"], "verified")

    def test_speaker_verification_passes_short_command_duration_to_embedding(self):
        import numpy as np

        with tempfile.TemporaryDirectory() as directory:
            profile_path = Path(directory) / "presenter.npy"
            np.save(profile_path, np.array([1.0, 0.0], dtype=np.float32))
            verifier = object.__new__(SpeakerVerifier)
            verifier.threshold = 0.65
            with patch(
                "modules.voice_identification.user_voice_path",
                return_value=profile_path,
            ):
                with patch.object(
                    verifier,
                    "embed",
                    return_value=np.array([1.0, 0.0], dtype=np.float32),
                ) as embed:
                    result = verifier.verify(
                        "presenter",
                        np.ones(8000, dtype=np.float32),
                        minimum_duration_seconds=MIN_COMMAND_SPEECH_SECONDS,
                    )

        self.assertEqual(result["status"], "verified")
        self.assertEqual(
            embed.call_args.kwargs["minimum_duration_seconds"],
            MIN_COMMAND_SPEECH_SECONDS,
        )
        self.assertTrue(embed.call_args.kwargs["pad_short_audio"])

    def test_short_command_audio_is_padded_instead_of_rejected(self):
        import numpy as np

        captured = {}

        class FakeEmbedding:
            def squeeze(self):
                return self

            def cpu(self):
                return self

            def numpy(self):
                return np.array([1.0, 0.0], dtype=np.float32)

        class FakeEncoder:
            def encode_batch(self, waveform):
                captured["samples"] = waveform.shape[-1]
                return FakeEmbedding()

        verifier = object.__new__(SpeakerVerifier)
        verifier._classifier = FakeEncoder()
        phase = 2 * np.pi * 180 * np.arange(4000, dtype=np.float32) / 16000
        short_command = 0.1 * np.sin(phase) + 0.04 * np.sin(2 * phase)
        embedding = verifier.embed(
            short_command,
            minimum_duration_seconds=0.5,
            pad_short_audio=True,
        )

        self.assertEqual(captured["samples"], 8000)
        self.assertEqual(embedding.shape, (2,))

    def test_voice_command_threshold_can_be_relaxed_for_short_words(self):
        import numpy as np

        with tempfile.TemporaryDirectory() as directory:
            profile_path = Path(directory) / "presenter.npy"
            np.save(profile_path, np.array([1.0, 0.0], dtype=np.float32))
            verifier = object.__new__(SpeakerVerifier)
            verifier.threshold = 0.65
            with patch(
                "modules.voice_identification.user_voice_path",
                return_value=profile_path,
            ):
                with patch.object(
                    verifier,
                    "embed",
                    return_value=np.array([0.5, 0.8660254], dtype=np.float32),
                ):
                    strict = verifier.verify(
                        "presenter",
                        np.ones(8000, dtype=np.float32),
                        minimum_duration_seconds=MIN_COMMAND_SPEECH_SECONDS,
                    )
                    relaxed = verifier.verify(
                        "presenter",
                        np.ones(8000, dtype=np.float32),
                        minimum_duration_seconds=MIN_COMMAND_SPEECH_SECONDS,
                        threshold=0.45,
                    )

        self.assertEqual(strict["status"], "failed")
        self.assertEqual(relaxed["status"], "verified")
        self.assertAlmostEqual(relaxed["similarity"], 0.5, places=3)
        self.assertEqual(relaxed["threshold"], 0.45)

    def test_invalid_domain_role_is_rejected(self):
        manager = PermissionManager({"School": {"Teacher": {"gestures": ["start"]}}})
        with self.assertRaises(ValueError):
            manager.profile("School", "Student")

    def test_project_permission_file_has_all_expected_roles(self):
        manager = PermissionManager(load_permissions())
        self.assertEqual(
            manager.roles("University"),
            ["Student", "Professor / Lecturer"],
        )
        self.assertEqual(manager.roles("School"), ["Student", "Teacher"])
        self.assertEqual(
            manager.roles("College"),
            ["Student", "Professor / Lecturer"],
        )
        self.assertEqual(
            manager.roles("Corporate / Company"),
            ["Employee", "Manager"],
        )
        for action in ("start", "pause", "next", "previous"):
            self.assertTrue(
                manager.allows("University", "Student", "voice_commands", action)
            )
        self.assertTrue(
            manager.allows("University", "Professor / Lecturer", "voice_commands", "pause")
        )
        self.assertTrue(
            manager.allows("School", "Teacher", "gestures", "pause")
        )
        self.assertTrue(
            manager.allows("School", "Student", "gestures", "pause")
        )
        for domain in manager.domains():
            for role in manager.roles(domain):
                for action in ("start", "pause", "next", "previous"):
                    self.assertTrue(
                        manager.allows(domain, role, "voice_commands", action)
                    )
                    self.assertTrue(
                        manager.allows(domain, role, "gestures", action)
                    )

    def test_gesture_requires_stability_and_release_before_retrigger(self):
        debounce = GestureDebouncer(stable_frames=3, cooldown_seconds=0)
        self.assertIsNone(debounce.update("open_palm", now=1))
        self.assertIsNone(debounce.update("open_palm", now=2))
        self.assertEqual(debounce.update("open_palm", now=3), "start")
        self.assertIsNone(debounce.update("open_palm", now=4))
        self.assertIsNone(debounce.update("No command gesture", now=4.5))
        self.assertIsNone(debounce.update(None, now=5))
        self.assertIsNone(debounce.update("closed_fist", now=6))
        self.assertIsNone(debounce.update("closed_fist", now=7))
        self.assertEqual(debounce.update("closed_fist", now=8), "pause")
        self.assertIsNone(debounce.update(None, now=9))
        self.assertIsNone(debounce.update("victory_sign", now=10))
        self.assertIsNone(debounce.update("victory_sign", now=11))
        self.assertEqual(debounce.update("victory_sign", now=12), "next")
        self.assertIsNone(debounce.update(None, now=13))
        self.assertIsNone(debounce.update("index_point", now=14))
        self.assertIsNone(debounce.update("index_point", now=15))
        self.assertEqual(debounce.update("index_point", now=16), "previous")

    def test_hand_classifier_recognizes_open_palm_and_fist_independent_of_vertical_axis(self):
        class Landmark:
            def __init__(self, x, y):
                self.x = x
                self.y = y

        def landmarks_for_fingers(finger_points):
            points = [Landmark(0.5, 0.9) for _ in range(21)]
            for tip, pip, mcp, (tx, ty, px, py, mx, my) in zip(
                (8, 12, 16, 20),
                (6, 10, 14, 18),
                (5, 9, 13, 17),
                finger_points,
            ):
                points[tip] = Landmark(tx, ty)
                points[pip] = Landmark(px, py)
                points[mcp] = Landmark(mx, my)
            return points

        open_palm = landmarks_for_fingers([
            (0.25, 0.30, 0.32, 0.50, 0.36, 0.66),
            (0.40, 0.25, 0.42, 0.48, 0.44, 0.66),
            (0.56, 0.25, 0.55, 0.48, 0.54, 0.66),
            (0.72, 0.34, 0.68, 0.52, 0.64, 0.66),
        ])
        closed_fist = landmarks_for_fingers([
            (0.43, 0.71, 0.39, 0.51, 0.36, 0.66),
            (0.50, 0.74, 0.48, 0.52, 0.46, 0.66),
            (0.57, 0.74, 0.57, 0.52, 0.56, 0.66),
            (0.64, 0.71, 0.66, 0.53, 0.65, 0.66),
        ])
        victory_sign = landmarks_for_fingers([
            (0.25, 0.30, 0.32, 0.50, 0.36, 0.66),
            (0.40, 0.25, 0.42, 0.48, 0.44, 0.66),
            (0.57, 0.74, 0.57, 0.52, 0.56, 0.66),
            (0.64, 0.71, 0.66, 0.53, 0.65, 0.66),
        ])
        index_point = landmarks_for_fingers([
            (0.25, 0.30, 0.32, 0.50, 0.36, 0.66),
            (0.50, 0.74, 0.48, 0.52, 0.46, 0.66),
            (0.57, 0.74, 0.57, 0.52, 0.56, 0.66),
            (0.64, 0.71, 0.66, 0.53, 0.65, 0.66),
        ])
        self.assertEqual(classify_hand_landmarks(open_palm), "open_palm")
        self.assertEqual(classify_hand_landmarks(closed_fist), "closed_fist")
        self.assertEqual(classify_hand_landmarks(victory_sign), "victory_sign")
        self.assertEqual(classify_hand_landmarks(index_point), "index_point")
        for points, expected in (
            (open_palm, "open_palm"),
            (closed_fist, "closed_fist"),
            (victory_sign, "victory_sign"),
            (index_point, "index_point"),
        ):
            wrist = points[0]
            for point in points:
                dx, dy = point.x - wrist.x, point.y - wrist.y
                point.x = wrist.x - dy
                point.y = wrist.y + dx
            self.assertEqual(classify_hand_landmarks(points), expected)

    def test_biometric_profile_creation_requires_and_records_consent(self):
        with self.assertRaises(ValueError):
            create_user("Presenter")
        with tempfile.TemporaryDirectory() as directory:
            users_file = Path(directory) / "users.json"
            with patch("modules.storage.USERS_FILE", users_file):
                user = create_user("Presenter", consent_given=True)
            self.assertTrue(user["biometric_consent"])
            self.assertTrue(user["consent_recorded_at"])

    def test_clear_registered_presenters_removes_only_biometric_templates(self):
        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            database = root / "database"
            faces = database / "face_encodings"
            voices = database / "voice_profiles"
            models = root / "models"
            users_file = database / "users.json"
            faces.mkdir(parents=True)
            voices.mkdir(parents=True)
            (faces / "presenter.yml").write_text("face", encoding="utf-8")
            (voices / "presenter.npy").write_bytes(b"voice")
            (faces / "keep.txt").write_text("unrelated", encoding="utf-8")
            users_file.write_text(
                json.dumps({"users": [{"id": "presenter"}]}),
                encoding="utf-8",
            )
            with patch.multiple(
                "modules.storage",
                DATABASE_DIR=database,
                FACE_DIR=faces,
                VOICE_DIR=voices,
                MODEL_DIR=models,
                USERS_FILE=users_file,
            ):
                removed = clear_registered_presenters()

            self.assertEqual(removed, 1)
            with patch("modules.storage.USERS_FILE", users_file):
                from modules.storage import list_users
                self.assertEqual(list_users(), [])
            self.assertFalse((faces / "presenter.yml").exists())
            self.assertFalse((voices / "presenter.npy").exists())
            self.assertTrue((faces / "keep.txt").exists())

    def test_face_duplicate_check_scans_existing_template_files(self):
        import numpy as np

        class FakeRecognizer:
            def predict(self, _sample):
                return 1, 20.0

        with tempfile.TemporaryDirectory() as directory:
            face_dir = Path(directory)
            (face_dir / "existing-presenter.yml").write_text("template")
            recognizer = object.__new__(FaceAuthenticator)
            recognizer.threshold = 65.0
            recognizer._recognizer_lock = threading.Lock()
            with patch.multiple("modules.storage", FACE_DIR=face_dir, VOICE_DIR=face_dir,
                                DATABASE_DIR=face_dir, MODEL_DIR=face_dir, USERS_FILE=face_dir / "users.json"):
                with patch.object(
                    recognizer, "extract_faces", return_value=[np.zeros((2, 2))]
                ):
                    with patch.object(
                        recognizer, "_get_recognizer", return_value=FakeRecognizer()
                    ):
                        self.assertEqual(
                            recognizer.find_duplicate([np.zeros((2, 2))]),
                            "existing-presenter",
                        )

    def test_face_enrollment_rejects_duplicate_before_writing_template(self):
        import numpy as np

        authenticator = object.__new__(FaceAuthenticator)
        with patch.object(
            authenticator,
            "extract_faces",
            return_value=[np.zeros((2, 2), dtype=np.uint8)],
        ):
            with patch.object(
                authenticator,
                "_find_duplicate_samples",
                return_value="existing-presenter",
            ):
                with self.assertRaisesRegex(
                    DuplicateEnrollmentError,
                    "already registered",
                ):
                    authenticator.enroll(
                        "new-presenter",
                        [np.zeros((2, 2), dtype=np.uint8)],
                        samples_required=1,
                    )

    def test_voice_enrollment_rejects_duplicate_before_writing_template(self):
        import numpy as np

        with tempfile.TemporaryDirectory() as directory:
            root = Path(directory)
            voice_dir = root / "profiles"
            voice_dir.mkdir()
            np.save(
                voice_dir / "existing-presenter.npy",
                np.array([1.0, 0.0], dtype=np.float32),
            )
            target_path = root / "new-presenter.npy"
            verifier = object.__new__(SpeakerVerifier)
            verifier.threshold = 0.65
            with patch.multiple("modules.storage", VOICE_DIR=voice_dir, FACE_DIR=voice_dir,
                                DATABASE_DIR=voice_dir, MODEL_DIR=voice_dir, USERS_FILE=voice_dir / "users.json"):
                with patch(
                    "modules.voice_identification.user_voice_path",
                    return_value=target_path,
                ):
                    with patch.object(
                        verifier,
                        "embed",
                        return_value=np.array([1.0, 0.0], dtype=np.float32),
                    ):
                        with self.assertRaisesRegex(
                            DuplicateEnrollmentError,
                            "already registered",
                        ):
                            verifier.enroll(
                                "new-presenter",
                                [np.ones(32000, dtype=np.float32)] * 3,
                            )

            self.assertFalse(target_path.exists())

    def test_voice_enrollment_rejects_repeated_matches_when_average_misses(self):
        import numpy as np

        with tempfile.TemporaryDirectory() as directory:
            voice_dir = Path(directory)
            np.save(voice_dir / "existing-presenter.npy", np.array([1.0, 0.0]))
            matching_sample = np.array([0.66, np.sqrt(1.0 - 0.66 ** 2)])
            verifier = SpeakerVerifier(threshold=0.65)
            with patch.multiple("modules.storage", VOICE_DIR=voice_dir, FACE_DIR=voice_dir,
                                DATABASE_DIR=voice_dir, MODEL_DIR=voice_dir, USERS_FILE=voice_dir / "users.json"), patch.object(
                verifier, "embed", side_effect=[matching_sample, matching_sample, np.array([-1.0, 0.0])],
            ):
                with self.assertRaises(DuplicateEnrollmentError):
                    verifier.enroll("new-presenter", [np.ones(32000)] * 3)

    def test_voice_duplicate_check_scans_existing_template_files(self):
        import numpy as np

        with tempfile.TemporaryDirectory() as directory:
            voice_dir = Path(directory)
            np.save(voice_dir / "existing-presenter.npy", np.array([1.0, 0.0]))
            verifier = object.__new__(SpeakerVerifier)
            verifier.threshold = 0.65
            with patch.multiple("modules.storage", VOICE_DIR=voice_dir, FACE_DIR=voice_dir,
                                DATABASE_DIR=voice_dir, MODEL_DIR=voice_dir, USERS_FILE=voice_dir / "users.json"):
                with patch.object(verifier, "embed", return_value=np.array([1.0, 0.0])):
                    self.assertEqual(
                        verifier.find_duplicate([np.array([0.0])]),
                        "existing-presenter",
                    )
                    self.assertIsNone(
                        verifier.find_duplicate(
                            [np.array([0.0])],
                            exclude_user_id="existing-presenter",
                        )
                    )

    def test_speaker_input_validation_rejects_silence_and_stationary_noise(self):
        import numpy as np

        sample_rate = 16000
        times = np.arange(sample_rate * 2, dtype=np.float32) / sample_rate
        tone = 0.1 * np.sin(2 * np.pi * 180 * times)
        speech_like = tone + 0.04 * np.sin(2 * np.pi * 360 * times)
        stationary_noise = np.random.default_rng(42).normal(
            0, 0.01, sample_rate * 2
        ).astype(np.float32)
        self.assertTrue(has_voiced_content(speech_like))
        self.assertFalse(has_voiced_content(tone))
        self.assertFalse(has_voiced_content(0.1 * np.sin(2 * np.pi * 200.3 * times)))
        self.assertFalse(has_voiced_content(stationary_noise))
        self.assertFalse(has_voiced_content(np.zeros(sample_rate * 2, dtype=np.float32)))

    def test_voice_command_recording_trims_silence_and_preserves_speech(self):
        import numpy as np

        sample_rate = 16000
        phase = 2 * np.pi * 180 * np.arange(sample_rate * 3, dtype=np.float32) / sample_rate
        speech = 0.1 * np.sin(phase) + 0.04 * np.sin(2 * phase)
        recording = np.concatenate((np.zeros(sample_rate), speech, np.zeros(sample_rate)))
        trimmed = trim_recording_silence(recording, sample_rate)
        self.assertLess(trimmed.size, recording.size)
        self.assertGreaterEqual(trimmed.size, sample_rate * 3)
        self.assertTrue(has_voiced_content(trimmed))

    def test_unavailable_powerpoint_surfaces_failure_for_every_action(self):
        controller = PresentationController()
        with patch(
            "modules.presentation_control.PresentationController._powerpoint_action",
            side_effect=PowerPointUnavailableError("test demo"),
        ):
            for action in (controller.start, controller.next_slide, controller.previous_slide, controller.pause):
                with self.subTest(action=action.__name__):
                    with self.assertRaisesRegex(RuntimeError, "PowerPoint unavailable"):
                        action()
                    self.assertEqual(controller.mode, "PowerPoint unavailable")

    def test_selected_presentation_is_used_when_starting(self):
        controller = PresentationController()
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "selected.pptx"
            path.write_bytes(b"placeholder")
            self.assertEqual(controller.select_presentation(path), path.resolve())
            with patch.object(
                controller,
                "_powerpoint_action",
                return_value="PowerPoint presentation running",
            ) as action:
                self.assertEqual(controller.start(), "PowerPoint presentation running")
            action.assert_called_once_with("start", path.resolve())

    def test_presentation_selection_rejects_missing_or_non_powerpoint_files(self):
        controller = PresentationController()
        with tempfile.TemporaryDirectory() as temporary:
            folder = Path(temporary)
            with self.assertRaises(FileNotFoundError):
                controller.select_presentation(folder / "missing.pptx")
            text_file = folder / "notes.txt"
            text_file.write_text("not a PowerPoint", encoding="utf-8")
            with self.assertRaises(ValueError):
                controller.select_presentation(text_file)

    def test_selected_presentation_opens_and_receives_controls(self):
        class FakeView:
            State = 0

            def __init__(self):
                self.actions = []

        class FakeWindows:
            def __init__(self):
                self.items = []

            @property
            def Count(self):
                return len(self.items)

            def __call__(self, index):
                return self.items[index - 1]

        class FakePresentations:
            def __init__(self, windows):
                self.items = []
                self.windows = windows
                self.opened_paths = []

            @property
            def Count(self):
                return len(self.items)

            def __call__(self, index):
                return self.items[index - 1]

            def Open(self, path, *_args):
                self.opened_paths.append(path)
                view = FakeView()
                presentation = types.SimpleNamespace(FullName=path)
                presentation.SlideShowSettings = types.SimpleNamespace(
                    Run=lambda: self.windows.items.append(
                        types.SimpleNamespace(Presentation=presentation, View=view)
                    )
                )
                self.items.append(presentation)
                return presentation

        windows = FakeWindows()
        presentations = FakePresentations(windows)
        app = types.SimpleNamespace(
            Presentations=presentations,
            SlideShowWindows=windows,
            Visible=False,
        )
        client = types.ModuleType("win32com.client")
        client.GetActiveObject = lambda _name: app
        win32com = types.ModuleType("win32com")
        win32com.__path__ = []
        win32com.client = client
        pythoncom = types.ModuleType("pythoncom")
        pythoncom.CoInitialize = lambda: None
        pythoncom.CoUninitialize = lambda: None

        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "selected.pptx"
            path.write_bytes(b"placeholder")
            with patch.dict(
                sys.modules,
                {
                    "pythoncom": pythoncom,
                    "win32com": win32com,
                    "win32com.client": client,
                },
            ):
                controller = PresentationController()
                controller.select_presentation(path)
                self.assertEqual(
                    controller.start(), "PowerPoint presentation running"
                )
                self.assertEqual(
                    controller.pause(), "PowerPoint presentation paused"
                )

        self.assertEqual(presentations.opened_paths, [str(path.resolve())])
        self.assertTrue(app.Visible)
        self.assertEqual(windows(1).View.State, 2)

    def test_presentation_controller_calls_powerpoint_view_actions(self):
        class FakeView:
            State = 0

            def __init__(self):
                self.actions = []

            def Next(self):
                self.actions.append("next")

            def Previous(self):
                self.actions.append("previous")

        class FakeWindows:
            Count = 1

            def __init__(self, view):
                self.view = view

            def __call__(self, _index):
                return types.SimpleNamespace(View=self.view, Presentation=types.SimpleNamespace(FullName="demo.pptx"))

        view = FakeView()
        app = types.SimpleNamespace(
            ActivePresentation=types.SimpleNamespace(FullName="demo.pptx"),
            SlideShowWindows=FakeWindows(view),
        )
        client = types.ModuleType("win32com.client")
        client.GetActiveObject = lambda _name: app
        win32com = types.ModuleType("win32com")
        win32com.__path__ = []
        win32com.client = client
        pythoncom = types.ModuleType("pythoncom")
        pythoncom.CoInitialize = lambda: None
        pythoncom.CoUninitialize = lambda: None

        with patch.dict(
            sys.modules,
            {
                "pythoncom": pythoncom,
                "win32com": win32com,
                "win32com.client": client,
            },
        ):
            controller = PresentationController()
            self.assertEqual(controller.start(), "PowerPoint presentation running")
            self.assertEqual(view.State, 1)
            self.assertEqual(controller.pause(), "PowerPoint presentation paused")
            self.assertEqual(view.State, 2)
            self.assertEqual(controller.next_slide(), "PowerPoint: next slide")
            self.assertEqual(controller.previous_slide(), "PowerPoint: previous slide")
        self.assertEqual(view.actions, ["next", "previous"])

    def test_slide_navigation_resumes_a_paused_powerpoint_show(self):
        class FakeView:
            State = 2

            def __init__(self):
                self.actions = []

            def Next(self):
                self.actions.append("next")

            def Previous(self):
                self.actions.append("previous")

        class FakeWindows:
            Count = 1

            def __init__(self, view):
                self.view = view

            def __call__(self, _index):
                return types.SimpleNamespace(View=self.view, Presentation=types.SimpleNamespace(FullName="demo.pptx"))

        view = FakeView()
        app = types.SimpleNamespace(
            ActivePresentation=types.SimpleNamespace(FullName="demo.pptx"),
            SlideShowWindows=FakeWindows(view),
        )
        client = types.ModuleType("win32com.client")
        client.GetActiveObject = lambda _name: app
        win32com = types.ModuleType("win32com")
        win32com.__path__ = []
        win32com.client = client
        pythoncom = types.ModuleType("pythoncom")
        pythoncom.CoInitialize = lambda: None
        pythoncom.CoUninitialize = lambda: None

        with patch.dict(
            sys.modules,
            {
                "pythoncom": pythoncom,
                "win32com": win32com,
                "win32com.client": client,
            },
        ):
            controller = PresentationController()
            self.assertEqual(controller.start(), "PowerPoint presentation running")
            view.State = 2
            self.assertEqual(controller.next_slide(), "PowerPoint: next slide")
            self.assertEqual(view.State, 1)
            view.State = 2
            self.assertEqual(
                controller.previous_slide(), "PowerPoint: previous slide"
            )
            self.assertEqual(view.State, 1)
        self.assertEqual(view.actions, ["next", "previous"])

    def test_presentation_controller_serializes_concurrent_voice_and_gesture_actions(self):
        state_lock = threading.Lock()
        active_calls = 0
        max_active_calls = 0
        actions = []

        def fake_action(action):
            nonlocal active_calls, max_active_calls
            with state_lock:
                active_calls += 1
                max_active_calls = max(max_active_calls, active_calls)
                actions.append(action)
            time.sleep(0.01)
            with state_lock:
                active_calls -= 1
            return f"done:{action}"

        controller = PresentationController()
        with patch.object(controller, "_powerpoint_action", side_effect=fake_action):
            controller.start()
            outcomes = []
            threads = [
                threading.Thread(target=lambda: outcomes.append(controller.pause())),
                threading.Thread(target=lambda: outcomes.append(controller.next_slide())),
            ]
            for thread in threads:
                thread.start()
            for thread in threads:
                thread.join()

        self.assertEqual(max_active_calls, 1)
        self.assertEqual(set(actions), {"start", "pause", "next"})
        self.assertCountEqual(outcomes, ["done:pause", "done:next"])

    def test_gesture_requires_a_timed_hold_and_cooldown(self):
        debounce = GestureDebouncer(stable_frames=1, cooldown_seconds=1.5, hold_seconds=0.5)
        self.assertIsNone(debounce.update("open_palm", now=10.0))
        self.assertIsNone(debounce.update("open_palm", now=10.49))
        self.assertEqual(debounce.update("open_palm", now=10.5), "start")
        self.assertIsNone(debounce.update("victory_sign", now=10.6))
        self.assertIsNone(debounce.update("victory_sign", now=11.99))
        self.assertEqual(debounce.update("victory_sign", now=12.0), "next")
        self.assertIsNone(debounce.update("victory_sign", now=14.0))

    def test_voice_commands_require_an_exact_wake_word_phrase(self):
        commands = {
            "slide start": "start", "slide stop": "pause", "SLIDE   NEXT": "next",
            "slide start presentation": "start", "slide pause": "pause",
            "slide previous": "previous", "slide agla": "next", "slide pichla": "previous",
        }
        for phrase, action in commands.items():
            self.assertEqual(resolve_command(phrase), action)
        for phrase in (
            "next", "start", "start presentation", "pause", "previous slide", "please slide next", "slide next please",
            "slide next slide next", "read the slide next", "slide [unk] next",
        ):
            self.assertIsNone(resolve_command(phrase), phrase)
        self.assertEqual(resolve_command("deck next", "deck"), "next")
        self.assertIsNone(resolve_command("slide next", "deck"))

    def test_one_word_voice_commands_require_push_to_talk(self):
        for spoken, action in (("next", "next"), ("previous", "previous"),
                               ("start", "start"), ("stop", "pause")):
            self.assertIsNone(resolve_command(spoken))
            self.assertEqual(resolve_command(spoken, push_to_talk=True), action)
        self.assertEqual(resolve_command("slide next", push_to_talk=True), "next")
        self.assertIsNone(resolve_command("please next", push_to_talk=True))
        with self.assertRaisesRegex(ValueError, "push-to-talk gate"):
            next(VoiceCommandRecognizer().listen(threading.Event(), push_to_talk=True))

    def test_thumb_up_and_fist_are_distinct_and_hold_feedback_tracks_progress(self):
        from types import SimpleNamespace

        landmarks = [SimpleNamespace(x=0.5, y=0.7) for _ in range(21)]
        for knuckle in (5, 9, 13, 17):
            landmarks[knuckle].y = 0.5
            landmarks[knuckle + 1].y = 0.48
            landmarks[knuckle + 3].y = 0.57
        self.assertEqual(classify_hand_landmarks(landmarks), "closed_fist")
        landmarks[3].y, landmarks[4].y = 0.48, 0.40
        self.assertEqual(classify_hand_landmarks(landmarks), "thumbs_up")
        landmarks[3].y, landmarks[4].y = 0.61, 0.68
        self.assertEqual(classify_hand_landmarks(landmarks, srs=True), "thumbs_down")
        landmarks[4].y = landmarks[8].y
        self.assertEqual(classify_hand_landmarks(landmarks, srs=True), "pinch")
        for index in (8, 12, 16):
            landmarks[index].y = 0.30
        self.assertEqual(classify_hand_landmarks(landmarks, srs=True), "three_fingers")
        srs_hold = GestureDebouncer(stable_frames=1, cooldown_seconds=0, hold_seconds=1, srs=True)
        self.assertIsNone(srs_hold.update("index_point", now=10))
        self.assertIsNone(srs_hold.update("index_point", now=10.99))
        self.assertEqual(srs_hold.update("index_point", now=11), "next")
        hold = GestureDebouncer(stable_frames=1, cooldown_seconds=1.5, hold_seconds=0.5)
        self.assertIsNone(hold.update("thumbs_up", now=10))
        self.assertEqual(hold.feedback(10.25), ("hold", 0.5))
        self.assertEqual(hold.update("thumbs_up", now=10.5), "start")
        self.assertEqual(hold.feedback(10.5), ("release", 1.0))
        self.assertIsNone(hold.update("closed_fist", now=10.7))
        self.assertEqual(hold.feedback(10.7)[0], "cooldown")
        self.assertIsNone(hold.update(None, now=10.8))
        self.assertEqual(hold.feedback(10.8), ("idle", 0.0))

    def test_voice_listener_stays_open_until_vosk_finishes_a_phrase(self):
        import numpy as np

        class FakeRecognizer:
            def __init__(self, _model, _sample_rate):
                self.calls = 0

            def SetWords(self, enabled):
                assert enabled

            def AcceptWaveform(self, _pcm):
                self.calls += 1
                return self.calls == 2

            def Result(self):
                return '{"text": "slide next", "result": [{"conf": 0.92}, {"conf": 0.88}]}'

        class FakeInputStream:
            def __init__(self, callback, **_kwargs):
                self.callback = callback

            def __enter__(self):
                speech = 0.1 * np.sin(
                    2 * np.pi * 180 * np.arange(16000 * 3, dtype=np.float32) / 16000
                )
                self.callback(speech.reshape(-1, 1), speech.size, None, None)
                silence = np.zeros(16000, dtype=np.float32)
                self.callback(silence.reshape(-1, 1), silence.size, None, None)
                return self

            def __exit__(self, *_args):
                return False

        fake_vosk = types.ModuleType("vosk")
        fake_vosk.KaldiRecognizer = FakeRecognizer
        recognizer = VoiceCommandRecognizer()
        stop_event = threading.Event()
        with patch.object(recognizer, "_load_model", return_value=object()):
            with patch("modules.voice_commands.sd.query_devices", return_value={"default_samplerate": 16000}):
                with patch("modules.voice_commands.sd.InputStream", FakeInputStream):
                    with patch.dict(sys.modules, {"vosk": fake_vosk}):
                        listener = recognizer.listen(stop_event)
                        events = []
                        while True:
                            event = next(listener)
                            events.append(event)
                            if event["kind"] == "command":
                                break
                        listener.close()

        speech_event = next(event for event in events if event["kind"] == "speech_started")
        meter_event = next(event for event in events if event["kind"] == "microphone_level")
        command = events[-1]
        self.assertGreater(meter_event["level"], 0)
        self.assertEqual(command["kind"], "command")
        self.assertEqual(command["action"], "next")
        self.assertGreaterEqual(command["audio"].size, 16000 * 3)

    def test_command_recognizer_trims_silence_before_vosk(self):
        import numpy as np

        observed: dict[str, int] = {}
        sample_rate = 16000
        speech = 0.1 * np.sin(
            2 * np.pi * 180 * np.arange(sample_rate * 3, dtype=np.float32) / sample_rate
        )
        audio = np.concatenate((np.zeros(sample_rate), speech, np.zeros(sample_rate)))

        class FakeRecognizer:
            def __init__(self, _model, _sample_rate):
                self.sample_count = 0
                self.endpoint_seen = False

            def SetWords(self, enabled):
                assert enabled

            def AcceptWaveform(self, pcm):
                self.sample_count += len(pcm) // 2
                observed["sample_count"] = self.sample_count
                if not self.endpoint_seen and self.sample_count >= speech.size:
                    self.endpoint_seen = True
                    return True
                return False

            def Result(self):
                return '{"text": "slide start", "result": [{"conf": 0.9}, {"conf": 0.8}]}'

            def FinalResult(self):
                return '{"text": ""}'

        fake_vosk = types.ModuleType("vosk")
        fake_vosk.KaldiRecognizer = FakeRecognizer
        recognizer = VoiceCommandRecognizer()
        with patch.object(recognizer, "_load_model", return_value=object()):
            with patch.dict(sys.modules, {"vosk": fake_vosk}):
                result = recognizer.recognize(audio)
                low_confidence = recognizer.recognize(audio, confidence_threshold=0.85)

        self.assertIsNone(low_confidence["action"])
        self.assertEqual(result["action"], "start")
        self.assertLess(observed["sample_count"], audio.size)
        self.assertGreaterEqual(observed["sample_count"], speech.size)


class MilestoneAuthenticationTests(unittest.TestCase):
    def test_movement_requires_prompted_direction_and_return(self):
        from modules.authentication_pipeline import FaceMovementChallenge, new_voice_challenge

        move = FaceMovementChallenge(-1)
        for x in (100, 100, 123, 100, 80):
            self.assertFalse(move.update((x, 50, 100, 100)))
        self.assertFalse(move.update((77, 50, 100, 100)))
        self.assertTrue(move.update((98, 50, 100, 100)))
        enrollment_phrases = [new_voice_challenge(2) for _ in range(3)]
        self.assertTrue(all(len(phrase.split()) == 2 for phrase in enrollment_phrases))
        phrases = [new_voice_challenge() for _ in range(20)]
        self.assertTrue(all(len(phrase.split()) == 4 for phrase in phrases))
        self.assertTrue(all(first != second for first, second in zip(phrases, phrases[1:])))

    def test_single_face_capture_skips_stale_and_multiple_face_frames(self):
        from types import SimpleNamespace
        from unittest.mock import Mock
        from interface.app import TriSenseApp

        stale, multiple, fresh = object(), object(), object()
        box = (100, 50, 100, 100)
        camera = SimpleNamespace(
            error=None, stopping=lambda: False,
            face_sample=Mock(side_effect=[
                (stale, (box,), 1),
                (stale, (box,), 1),
                (multiple, (box, box), 2),
                (fresh, (box,), 3),
            ]),
        )
        app = SimpleNamespace(camera=camera)
        self.assertIs(TriSenseApp._wait_for_single_face(app, threading.Event()), fresh)

    def test_sqlite_migration_draft_and_lockout(self):
        import json
        import sqlite3
        from contextlib import closing
        from modules import storage

        with tempfile.TemporaryDirectory() as directory:
            legacy = Path(directory) / "users.json"
            legacy.write_text(json.dumps({"users": [{
                "id": "f" * 32, "name": "Existing", "face_enrolled": True, "voice_enrolled": True,
            }]}), encoding="utf8")
            with patch.object(storage, "USERS_FILE", legacy):
                self.assertEqual([user["name"] for user in storage.list_users()], ["Existing"])
                legacy.write_text('{"users": []}', encoding="utf8")
                self.assertEqual([user["name"] for user in storage.list_users()], ["Existing"])
                draft = storage.create_user("Presenter", consent_given=True, enrollment_draft=True)
                with self.assertRaisesRegex(ValueError, "already exists"):
                    storage.create_user(" presenter ", consent_given=True)
                user_id = draft["id"]
                storage.update_user(user_id, face_enrolled=True)
                self.assertEqual(len(storage.list_users()), 1)
                storage.update_user(user_id, voice_enrolled=True)
                self.assertEqual(len(storage.list_users()), 2)
                with closing(sqlite3.connect(legacy.with_suffix(".sqlite3"))) as connection:
                    face, voice = connection.execute(
                        "SELECT face_template, voice_template FROM presenters WHERE id = ?", (user_id,)
                    ).fetchone()
                self.assertTrue(face.endswith(".yml") and voice.endswith(".npy"))
                self.assertEqual(storage.record_login_outcome(user_id, False, now=100), 0)
                self.assertEqual(storage.record_login_outcome(user_id, False, now=101), 0)
                self.assertEqual(storage.record_login_outcome(user_id, False, now=102), 300)
                self.assertEqual(storage.record_login_outcome(user_id, True, now=103), 299)
                self.assertEqual(storage.login_lock_remaining({"login_locked_until": 162}, now=103), 59)
                self.assertEqual(storage.record_login_outcome(user_id, False, now=401), 1)
                self.assertEqual(storage.record_login_outcome(user_id, False, now=402), 0)
                self.assertEqual(storage.get_user(user_id)["login_failures"], 1)
                self.assertEqual(storage.record_login_outcome(user_id, True, now=403), 0)
                self.assertEqual(storage.get_user(user_id)["login_failures"], 0)

    def test_face_mismatch_and_timeout_never_open_the_microphone(self):
        from queue import Queue
        from types import SimpleNamespace
        from unittest.mock import Mock
        from interface.app import TriSenseApp

        for frame, should_count in ((object(), True), (None, False)):
            with self.subTest(should_count=should_count):
                app = SimpleNamespace(
                    _auth_stop=threading.Event(), events=Queue(),
                    _wait_for_single_face=Mock(return_value=frame),
                    pipeline=SimpleNamespace(verify_face=Mock(return_value={"status": "failed"})),
                    _get_speaker_verifier=Mock(), _capture_login_voice=Mock(),
                )
                profile = {"id": "test", "face_enrolled": True, "voice_enrolled": True}
                with patch("interface.app.get_user", return_value=profile), patch(
                    "interface.app.has_current_voice_template", return_value=True,
                ), patch("interface.app.refresh_login_lock", return_value=0), patch(
                    "interface.app.record_login_outcome", return_value=0
                ) as outcome:
                    TriSenseApp._authenticate(app, "test")
                app._get_speaker_verifier.assert_not_called()
                app._capture_login_voice.assert_not_called()
                self.assertEqual(outcome.called, should_count)
                kind, result = app.events.get_nowait()
                if kind == "auth_message":
                    kind, result = app.events.get_nowait()
                self.assertEqual(kind, "authentication")
                self.assertEqual(result.overall_status, "Access Denied")

    def test_successful_login_verifies_face_before_capturing_voice(self):
        from queue import Queue
        from types import SimpleNamespace
        from unittest.mock import Mock
        from interface.app import TriSenseApp

        order = []
        def face(*_args, **_kwargs):
            order.append("face")
            return {"status": "verified", "user_id": "test", "name": "Presenter"}

        def capture(*_args):
            order.append("capture")
            return object()

        def voice(*_args, **_kwargs):
            order.append("voice")
            return {"status": "verified", "embedding": "test-embedding"}

        app = SimpleNamespace(
            _auth_stop=threading.Event(), events=Queue(),
            _wait_for_single_face=Mock(return_value=object()),
            pipeline=SimpleNamespace(verify_face=face),
            _get_speaker_verifier=Mock(return_value=SimpleNamespace(prepare=Mock(), verify=voice)),
            _capture_login_voice=capture,
        )
        with patch("interface.app.get_user", return_value={"face_enrolled": True, "voice_enrolled": True}), patch(
            "interface.app.has_current_voice_template", return_value=True,
        ), patch("interface.app.refresh_login_lock", return_value=0), patch(
            "interface.app.record_login_outcome", return_value=0
        ) as outcome:
            TriSenseApp._authenticate(app, "test")
        self.assertEqual(order, ["face", "capture", "voice"])
        outcome.assert_called_once_with("test", verified=True)
        self.assertEqual(app._session_voice_embedding, "test-embedding")
        while app.events.qsize() > 1:
            app.events.get_nowait()
        self.assertEqual(app.events.get_nowait()[1].overall_status, "Authorized")


if __name__ == "__main__":
    unittest.main()
