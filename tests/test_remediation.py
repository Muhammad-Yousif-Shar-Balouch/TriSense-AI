import subprocess
import sys
import tempfile
import threading
import unittest
from queue import Queue
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock, patch
from zipfile import ZipFile

from interface.app import TriSenseApp
from modules import profile_recovery, storage
from modules.authentication_pipeline import AuthenticationResult
from interface import app as application
from modules import voice_identification
from modules.voice_commands import VoiceCommandRecognizer, resolve_command
from modules.presentation_control import PresentationController
from modules.permission_manager import PermissionManager
from modules import face_authentication
import numpy as np


class DeviceFailureTests(unittest.TestCase):
    def test_microphone_open_error_is_distinct_from_capture_error(self):
        sd = voice_identification.sd
        with patch.object(sd, "query_devices", return_value={"default_samplerate": 16000}):
            with patch.object(sd, "rec", side_effect=sd.PortAudioError("open failed")):
                with self.assertRaises(voice_identification.MicrophoneInitializationError):
                    voice_identification.record_audio(1)
            with patch.object(sd, "rec"), patch.object(sd, "wait", side_effect=sd.PortAudioError("read failed")):
                with self.assertRaises(voice_identification.MicrophoneCaptureError):
                    voice_identification.record_audio(1)

    def test_phrase_recording_rejects_input_overflow(self):
        sd = voice_identification.sd
        status = sd.CallbackFlags()
        status.input_overflow = True
        with patch.object(sd, "query_devices", return_value={"default_samplerate": 16000}), \
             patch.object(sd, "rec", return_value=np.ones((1600, 1), dtype=np.float32)), \
             patch.object(sd, "wait", side_effect=[status, None]) as wait:
            with self.assertRaisesRegex(RuntimeError, "interrupted or invalid audio"):
                voice_identification.record_audio(0.1, device=1)
            audio = voice_identification.record_audio(0.1, device=1)
        wait.assert_called_with(ignore_errors=False)
        np.testing.assert_array_equal(audio, np.ones(1600, dtype=np.float32))

    def test_recording_progress_uses_input_level_and_rejects_overflow(self):
        sd = voice_identification.sd
        stream = Mock()
        stream.__enter__ = Mock(return_value=stream)
        stream.__exit__ = Mock(return_value=False)
        block = np.full((1600, 1), 0.25, dtype=np.float32)
        progress = Mock()
        stream.read.side_effect = [(block, False), (block, True)]
        with (patch.object(sd, "query_devices", return_value={"default_samplerate": 16000}),
              patch.object(sd, "InputStream", return_value=stream)):
            audio = voice_identification.record_audio(0.1, progress=progress)
            np.testing.assert_array_equal(audio, block[:, 0])
            self.assertEqual([call.args for call in progress.call_args_list],
                             [(0, 0.1), (0.25, 0)])
            with self.assertRaises(voice_identification.MicrophoneCaptureError):
                voice_identification.record_audio(0.1, progress=progress)
        self.assertEqual(stream.__exit__.call_count, 2)

    def test_invalid_audio_aborts_command_and_closes_input_stream(self):
        stream = Mock()
        def factory(callback, **_kwargs):
            callback(np.full((12, 1), np.nan, dtype=np.float32), 12, None, None)
            return stream
        stream.__enter__ = Mock(return_value=stream)
        stream.__exit__ = Mock(return_value=False)
        recognizer = VoiceCommandRecognizer()
        with patch.object(recognizer, "_load_model"), patch.object(recognizer, "_new_recognizer") as vosk:
            with patch("modules.voice_commands.sd.query_devices", return_value={"default_samplerate": 16000}):
                with patch("modules.voice_commands.sd.InputStream", side_effect=factory):
                    events = recognizer.listen(threading.Event())
                    self.assertEqual(next(events)["kind"], "listening_started")
                    with self.assertRaisesRegex(RuntimeError, "invalid audio"):
                        next(events)
        stream.__exit__.assert_called_once()
        vosk.return_value.AcceptWaveform.assert_not_called()

    def test_camera_never_returns_an_expired_frame_or_face_sample(self):
        camera = object.__new__(application.CameraService)
        frame = np.zeros((8, 8, 3), dtype=np.uint8)
        camera._lock = threading.Lock()
        camera._latest, camera._sequence = frame, 7
        camera._face_sample, camera._face_sequence = (frame, ((0, 0, 2, 2),), 4), 4
        camera._frame_captured_at = camera._face_captured_at = 10
        with patch.object(application.time, "monotonic", return_value=10.5):
            np.testing.assert_array_equal(camera.latest()[0], frame)
            self.assertEqual(len(camera.face_sample()[1]), 1)
        with patch.object(application.time, "monotonic", return_value=12):
            self.assertEqual(camera.latest(), (None, 7))
            self.assertEqual(camera.face_sample(), (None, (), 4))


class RecoveryPolicyTests(unittest.TestCase):
    def test_elevated_account_must_be_listed_and_token_closes_on_both_paths(self):
        sid = "S-1-5-21-42"
        token = Mock(spec=["Close"])
        registry = Mock()
        registry.__enter__ = Mock()
        registry.__exit__ = Mock()
        with patch.object(profile_recovery.shell, "IsUserAnAdmin", return_value=True):
            with patch.object(profile_recovery.win32security, "OpenProcessToken", return_value=token):
                with patch.object(profile_recovery.win32security, "GetTokenInformation", return_value=(object(),)):
                    with patch.object(profile_recovery.win32security, "ConvertSidToStringSid", return_value=sid):
                        with patch.object(profile_recovery.winreg, "OpenKey", return_value=registry):
                            with patch.object(profile_recovery.winreg, "QueryValueEx", side_effect=[
                                ([sid], profile_recovery.winreg.REG_MULTI_SZ),
                                (["other"], profile_recovery.winreg.REG_MULTI_SZ),
                            ]):
                                self.assertEqual(profile_recovery._designated_administrator(), sid)
                                with self.assertRaises(PermissionError):
                                    profile_recovery._designated_administrator()
        self.assertEqual(token.Close.call_count, 2)


class ManualPolicyTests(unittest.TestCase):
    def test_explicit_manual_policy_and_legacy_voice_policy(self):
        manager = PermissionManager({"Demo": {
            "Explicit": {"manual": [], "voice_commands": ["start"]},
            "Legacy": {"voice_commands": ["start"]},
        }})
        self.assertFalse(manager.allows("Demo", "Explicit", "manual", "start"))
        self.assertTrue(manager.allows("Demo", "Explicit", "voice_commands", "start"))
        self.assertTrue(manager.allows("Demo", "Legacy", "manual", "start"))


class GestureSettingsTests(unittest.TestCase):
    def test_worker_uses_configured_cooldown(self):
        stop = threading.Event()
        stop.set()
        for cooldown in (0.25, 3.75):
            with self.subTest(cooldown=cooldown):
                app = SimpleNamespace(
                    settings={"gesture_stable_frames": 6, "gesture_cooldown_seconds": cooldown},
                    events=Mock(),
                )
                with patch.object(application, "HandGestureRecognizer") as recognizer:
                    TriSenseApp._gesture_loop(app, stop)
                recognizer.assert_called_once_with(6, cooldown, hold_seconds=0.5)
                recognizer.return_value.close.assert_called_once_with()


class PowerPointTargetTests(unittest.TestCase):
    def test_server_execution_failure_reports_windows_startup_and_keeps_cause(self):
        from modules.presentation_control import PowerPointUnavailableError

        client = Mock()
        client.GetActiveObject.side_effect = OSError("no running instance")
        launch_error = OSError("server execution failed")
        launch_error.hresult = -2146959355
        client.DispatchEx.side_effect = launch_error
        with self.assertRaisesRegex(PowerPointUnavailableError, "0x80080005.*Start menu") as raised:
            PresentationController._perform_powerpoint_action("start", client, Path("selected.pptx"))
        self.assertIs(raised.exception.__cause__, launch_error)

    def test_disconnected_navigation_does_not_start_powerpoint(self):
        client = Mock()
        client.GetActiveObject.side_effect = OSError("disconnected")
        from modules.presentation_control import PowerPointUnavailableError
        with self.assertRaises(PowerPointUnavailableError):
            PresentationController._perform_powerpoint_action("next", client, Path("selected.pptx"))
        client.DispatchEx.assert_not_called()

    def test_unselected_control_matches_the_active_presentation_instead_of_first_window(self):
        active = SimpleNamespace(FullName="active.pptx")
        wrong = SimpleNamespace(FullName="other.pptx")
        views = [Mock(State=1), Mock(State=1)]
        windows = [SimpleNamespace(Presentation=deck, View=view)
                   for deck, view in zip((wrong, active), views)]
        collection = Mock(side_effect=lambda index: windows[index - 1], Count=2)
        powerpoint = SimpleNamespace(ActivePresentation=active, SlideShowWindows=collection)
        client = Mock()
        client.GetActiveObject.return_value = powerpoint
        status, bound_path = PresentationController._perform_powerpoint_action("start", client)
        self.assertEqual(status, "PowerPoint presentation running")
        powerpoint.ActivePresentation = wrong
        self.assertEqual(
            PresentationController._perform_powerpoint_action("next", client, active_slideshow=bound_path),
            ("PowerPoint: next slide", "active.pptx"),
        )
        views[0].Next.assert_not_called()
        views[1].Next.assert_called_once_with()


class EventPumpTests(unittest.TestCase):
    def test_processing_failure_is_visible_and_pump_is_rescheduled(self):
        app = SimpleNamespace(
            _drain_events=Mock(side_effect=[OSError("fixture failure"), None]),
            after=Mock(),
        )
        app._pump_events = lambda: TriSenseApp._pump_events(app)
        with self.assertRaisesRegex(OSError, "fixture failure"):
            app._pump_events()
        app.after.assert_called_once_with(100, app._pump_events)
        app.after.call_args.args[1]()
        self.assertEqual(app._drain_events.call_count, 2)

    def test_failed_profile_reload_revokes_session_and_delivers_following_event(self):
        events = Queue()
        events.put(("authentication", AuthenticationResult(overall_status="Authorized", user_id="owner")))
        events.put(("auth_message", "fixture"))
        app = SimpleNamespace(
            events=events, _page="Two-stage authentication", auth_button=None,
            face_status=Mock(), voice_status=Mock(), overall_status=Mock(),
            presenter_status=Mock(), auth_message=Mock(), auth_preview_hint=Mock(),
            _session_voice_embedding=object(), authenticated_user={"id": "owner"}, after=Mock(),
        )
        with patch.object(application, "get_user", side_effect=OSError("fixture read failure")):
            TriSenseApp._drain_events(app)
        self.assertIsNone(app.authenticated_user)
        self.assertIsNone(app._session_voice_embedding)
        self.assertEqual(app.auth_result.overall_status, "Access Denied")
        self.assertIn("fixture read failure", app.auth_result.reason)
        self.assertTrue(events.empty())
        app.after.assert_not_called()


class DefenseDeckTests(unittest.TestCase):
    def test_defense_decks_report_the_current_implementation_and_validation_scope(self):
        root = Path(__file__).resolve().parents[1]
        for name in ("TriSense_AI_FYP_Defense_5_Slides", "TriSense_AI_FYP_Defense_5_Slides_Revised"):
            with self.subTest(name=name), ZipFile(root / f"{name}.pptx") as deck:
                self.assertIsNone(deck.testzip())
                self.assertIn(b"PowerPoint COM automation", deck.read("ppt/slides/slide2.xml"))
                slide = deck.read("ppt/slides/slide3.xml")
                self.assertNotIn(b"fuzzy command resolution", slide)
                self.assertNotIn(b"30%", slide)
        with ZipFile(root / "TriSense_AI_Multimodal_Presentation_Control.pptx") as deck:
            self.assertIsNone(deck.testzip())
            self.assertNotIn(b"30%", deck.read("ppt/slides/slide1.xml"))
            slide = deck.read("ppt/slides/slide5.xml")
            self.assertIn(b"Pending: webcam and microphone tests", slide)
            self.assertIn(b"Pending: room and device threshold calibration", slide)


class EnrollmentShutdownTests(unittest.TestCase):
    def test_pending_cleanup_does_not_keep_the_process_alive(self):
        worker = Mock()
        worker.is_alive.return_value = True
        app = SimpleNamespace(
            enrollment_user={"id": "draft"},
            _created_profile_ids={"draft"},
            _enrollment_worker=worker,
            _discard_draft=Mock(),
        )
        with patch.object(application.threading, "Thread") as thread:
            TriSenseApp._cancel_enrollment_draft(app)
        self.assertIsNone(app.enrollment_user)
        self.assertTrue(thread.call_args.kwargs["daemon"])
        thread.return_value.start.assert_called_once_with()
        thread.call_args.kwargs["target"]()
        worker.join.assert_called_once_with()
        app._discard_draft.assert_called_once_with("draft")


class VoicePhraseContractTests(unittest.TestCase):
    def test_wakeless_long_start_requires_push_to_talk(self):
        self.assertIsNone(resolve_command("start presentation"))
        self.assertIsNone(resolve_command("start presentation", wake_word="deck"))
        self.assertEqual(resolve_command("start presentation", wake_word="deck", push_to_talk=True), "start")
        self.assertEqual(resolve_command("deck start presentation", wake_word="deck"), "start")

    def test_voice_command_verifies_and_dispatches_without_persistent_diagnostics(self):
        user = {"id": "owner", "voice_template_version": 3}
        auth = AuthenticationResult(
            face_status="Verified", voice_status="Verified",
            overall_status="Authorized", user_id="owner",
        )
        command = {
            "kind": "command", "action": "next", "text": "slide next",
            "confidence": 0.9, "audio": np.zeros(16000, dtype=np.float32),
        }
        app = SimpleNamespace(
            authenticated_user=user, auth_result=auth, settings={},
            voice_commands=Mock(), _voice_listening=threading.Event(),
            _mic_enabled=True, _last_voice_action=-10.0, events=Queue(),
            pipeline=Mock(), _session_voice_embedding=None, _execute_action=Mock(),
        )
        app.voice_commands.listen.return_value = (item for item in (command,))
        app.pipeline.verify_voice.return_value = {"status": "verified"}
        TriSenseApp._voice_command_loop(app, threading.Event())
        app.pipeline.verify_voice.assert_called_once()
        app._execute_action.assert_called_once_with("next", "voice")
        self.assertEqual(app.events.get_nowait(), ("recognized_command", "slide next"))


class CorruptTemplateTests(unittest.TestCase):
    def test_corrupt_face_template_identifies_the_file_and_fails_closed(self):
        authenticator = face_authentication.FaceAuthenticator()
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            path = directory / "unreadable.yml"
            path.write_text("invalid synthetic face template", encoding="utf-8")
            with patch.multiple(storage, FACE_DIR=directory, VOICE_DIR=directory,
                                DATABASE_DIR=directory, MODEL_DIR=directory, USERS_FILE=directory / "users.json"):
                with self.assertRaisesRegex(ValueError, "duplicate faces.*unreadable.yml"):
                    authenticator._find_duplicate_samples([np.zeros((200, 200), dtype=np.uint8)])

    def test_corrupt_voice_template_identifies_the_file_and_fails_closed(self):
        with tempfile.TemporaryDirectory() as temporary:
            directory = Path(temporary)
            path = directory / "unreadable.npy"
            path.write_bytes(b"invalid synthetic template")
            with patch.multiple(storage, FACE_DIR=directory, VOICE_DIR=directory,
                                DATABASE_DIR=directory, MODEL_DIR=directory, USERS_FILE=directory / "users.json"):
                verifier = voice_identification.SpeakerVerifier()
                with self.assertRaisesRegex(ValueError, "duplicate voices.*unreadable.npy"):
                    verifier._find_duplicate_profile(np.array([1.0, 0.0]))
                np.save(path, np.array([1.0, 0.0]))
                self.assertEqual(
                    verifier._find_duplicate_profile(np.array([1.0, 0.0])), "unreadable"
                )


class StartupSettingsTests(unittest.TestCase):
    def test_bad_settings_are_reported_and_left_intact(self):
        with tempfile.TemporaryDirectory() as temporary:
            path = Path(temporary) / "settings.json"
            with patch.multiple(
                storage, SETTINGS_FILE=path, DATABASE_DIR=path.parent,
                FACE_DIR=path.parent / "faces", VOICE_DIR=path.parent / "voices",
                MODEL_DIR=path.parent / "models",
            ):
                self.assertEqual(storage.load_settings()["camera_index"], 0)
                for data in ("{", "[]", '{"camera_index": "bad"}'):
                    with self.subTest(data=data):
                        path.write_text(data, encoding="utf-8")
                        with patch.object(application.messagebox, "showerror") as alert:
                            with self.assertRaises(SystemExit) as error:
                                application.run()
                        self.assertEqual(error.exception.code, 1)
                        self.assertIn("settings.json", alert.call_args.args[1])
                        self.assertEqual(path.read_text(encoding="utf-8"), data)


class ProfileOwnershipTests(unittest.TestCase):
    def test_management_requires_the_authenticated_owner_or_a_local_draft(self):
        profile = {"id": "owner"}
        app = SimpleNamespace(
            auth_result=AuthenticationResult(),
            authenticated_user=None,
            _created_profile_ids={"draft"},
        )
        self.assertFalse(TriSenseApp._may_manage_profile(app, profile))
        app.auth_result = AuthenticationResult(
            face_status="Verified", voice_status="Verified",
            overall_status="Authorized", user_id="owner",
        )
        app.authenticated_user = profile
        self.assertTrue(TriSenseApp._may_manage_profile(app, profile))
        self.assertFalse(TriSenseApp._may_manage_profile(app, {"id": "other"}))
        self.assertTrue(TriSenseApp._may_manage_profile(
            app, {"id": "draft", "enrollment_draft": True},
        ))


class TemplateDeletionTests(unittest.TestCase):
    def setUp(self):
        temporary = self.enterContext(tempfile.TemporaryDirectory())
        root = Path(temporary)
        self.enterContext(patch.multiple(
            storage, DATABASE_DIR=root, FACE_DIR=root / "faces",
            VOICE_DIR=root / "voices", MODEL_DIR=root / "models",
            USERS_FILE=root / "users.json",
        ))
        self.user_id = storage.create_user("Synthetic presenter", True)["id"]
        self.face = storage.user_face_path(self.user_id)
        self.voice = storage.user_voice_path(self.user_id)
        self.face.write_bytes(b"synthetic face")

    def test_startup_discards_only_abandoned_draft_and_its_partial_files(self):
        draft = storage.create_user("Interrupted", True, enrollment_draft=True)["id"]
        face = storage.user_face_path(draft)
        voice = storage.user_voice_path(draft).with_suffix(".tmp.npy")
        face.write_bytes(b"partial enrollment")
        voice.write_bytes(b"interrupted write")
        with storage.lock_presenter_workspace():
            with self.assertRaisesRegex(OSError, "Cannot lock presenter data"):
                storage.lock_presenter_workspace()
            self.assertEqual(storage.recover_enrollment_drafts(), 1)
            self.assertEqual(storage.recover_enrollment_drafts(), 0)
        self.assertIsNone(storage.get_user(draft))
        self.assertFalse(face.exists())
        self.assertFalse(voice.exists())
        self.assertEqual(self.face.read_bytes(), b"synthetic face")
        self.assertFalse(storage.delete_user(self.user_id, draft_only=True))

    def test_failed_draft_cleanup_leaves_data_recoverable_on_retry(self):
        draft = storage.create_user("Interrupted", True, enrollment_draft=True)["id"]
        face = storage.user_face_path(draft)
        voice = storage.user_voice_path(draft).with_suffix(".tmp.npy")
        face.write_bytes(b"partial enrollment")
        voice.mkdir()
        with storage.lock_presenter_workspace():
            with self.assertRaises(OSError):
                storage.recover_enrollment_drafts()
            self.assertIsNotNone(storage.get_user(draft))
            self.assertEqual(face.read_bytes(), b"partial enrollment")
            voice.rmdir()
            self.assertEqual(storage.recover_enrollment_drafts(), 1)
        self.assertFalse(face.exists())

    def test_terminated_process_releases_workspace_lock_before_restart_cleanup(self):
        program = """
import sys, time
from pathlib import Path
from modules import storage
root = Path(sys.argv[1])
storage.DATABASE_DIR = root
storage.FACE_DIR = root / 'faces'
storage.VOICE_DIR = root / 'voices'
storage.MODEL_DIR = root / 'models'
storage.USERS_FILE = root / 'users.json'
lease = storage.lock_presenter_workspace()
draft = storage.create_user('Terminated capture', True, enrollment_draft=True)['id']
storage.user_face_path(draft).with_suffix('.tmp.yml').write_bytes(b'interrupted fixture')
print(draft, flush=True)
time.sleep(30)
"""
        with subprocess.Popen(
            [sys.executable, "-B", "-c", program, str(storage.DATABASE_DIR)],
            stdout=subprocess.PIPE, text=True,
        ) as child:
            try:
                received = Queue()
                threading.Thread(target=lambda: received.put(child.stdout.readline()), daemon=True).start()
                draft = received.get(timeout=10).strip()
                self.assertIsNotNone(storage.get_user(draft))
                with self.assertRaises(OSError):
                    storage.lock_presenter_workspace()
            finally:
                child.kill()
                child.wait(timeout=5)
        with storage.lock_presenter_workspace():
            self.assertEqual(storage.recover_enrollment_drafts(), 1)
        self.assertIsNone(storage.get_user(draft))
        self.assertFalse(storage.user_face_path(draft).with_suffix(".tmp.yml").exists())
        self.assertTrue(self.face.exists())

    def test_recovery_requires_admin_and_one_time_approval_and_preserves_profile(self):
        storage.update_user(self.user_id, domain="Demo", role="Presenter")
        self.voice.write_bytes(b"original")
        with patch.object(profile_recovery, "_designated_administrator", side_effect=PermissionError):
            with self.assertRaises(PermissionError):
                profile_recovery.issue_approval(self.user_id)
        with patch.object(profile_recovery, "_designated_administrator", return_value="S-1-5-21-42"):
            code = profile_recovery.issue_approval(self.user_id)
        with self.assertRaises(PermissionError):
            profile_recovery.begin_recovery(self.user_id, "x" * 43)
        draft = profile_recovery.begin_recovery(self.user_id, code)["id"]
        with self.assertRaises(PermissionError):
            profile_recovery.begin_recovery(self.user_id, code)
        with self.assertRaises(ValueError):
            profile_recovery.finish_recovery(draft)
        self.assertEqual(self.voice.read_bytes(), b"original")
        storage.user_face_path(draft).write_bytes(b"replacement face")
        storage.user_voice_path(draft).write_bytes(b"replacement voice")
        storage.update_user(draft, face_enrolled=True, voice_enrolled=True, voice_template_version=3)
        self.assertIsNone(storage.get_user(self.user_id).get("template_id"))
        profile_recovery.finish_recovery(draft)
        user = storage.get_user(self.user_id)
        self.assertEqual((user["id"], user["domain"], user["role"]), (self.user_id, "Demo", "Presenter"))
        self.assertEqual(user["template_id"], draft)
        self.assertIsNone(storage.get_user(draft))
        self.assertFalse(self.voice.exists())
        self.assertEqual(storage.user_voice_path(draft).read_bytes(), b"replacement voice")
        with storage._presenter_reader() as connection:
            audit = connection.execute("SELECT event FROM recovery_audit ORDER BY rowid").fetchall()
        self.assertEqual(audit, [("issued",), ("redeemed",), ("completed",)])

    def test_cancelled_recovery_preserves_previous_template_and_records_discard(self):
        with patch.object(profile_recovery, "_designated_administrator", return_value="S-1-5-21-42"):
            code = profile_recovery.issue_approval(self.user_id)
        draft = profile_recovery.begin_recovery(self.user_id, code)["id"]
        storage.user_face_path(draft).write_bytes(b"incomplete")
        self.assertTrue(storage.delete_user(draft, draft_only=True))
        self.assertEqual(self.face.read_bytes(), b"synthetic face")
        with storage._presenter_reader() as connection:
            self.assertEqual(connection.execute("SELECT event FROM recovery_audit ORDER BY rowid DESC LIMIT 1")
                             .fetchone(), ("discarded",))

    def test_recovery_approval_is_bound_to_one_profile_and_expires(self):
        other = storage.create_user("Other presenter", True)["id"]
        with patch.object(profile_recovery, "_designated_administrator", return_value="S-1-5-21-42"):
            with patch.object(profile_recovery.time, "time", return_value=100):
                code = profile_recovery.issue_approval(self.user_id)
                with self.assertRaises(PermissionError):
                    profile_recovery.begin_recovery(other, code)
        with patch.object(profile_recovery.time, "time", return_value=1000):
            with self.assertRaises(PermissionError):
                profile_recovery.begin_recovery(self.user_id, code)
        self.assertEqual(len(storage.list_users(include_drafts=True)), 2)

    def test_failed_recovery_publication_restores_original_and_retains_replacement(self):
        with patch.object(profile_recovery, "_designated_administrator", return_value="S-1-5-21-42"):
            code = profile_recovery.issue_approval(self.user_id)
        draft = profile_recovery.begin_recovery(self.user_id, code)["id"]
        storage.user_face_path(draft).write_bytes(b"replacement face")
        storage.user_voice_path(draft).write_bytes(b"replacement voice")
        storage.update_user(draft, face_enrolled=True, voice_enrolled=True, voice_template_version=3)
        def fail_after_stage(connection, templates):
            storage._stage_template_deletion(connection, templates)
            raise OSError("fixture publication failure")
        with patch.object(profile_recovery, "_stage_template_deletion", side_effect=fail_after_stage):
            with self.assertRaisesRegex(OSError, "fixture publication failure"):
                profile_recovery.finish_recovery(draft)
        self.assertEqual(self.face.read_bytes(), b"synthetic face")
        self.assertTrue(storage.get_user(draft)["enrollment_draft"])
        self.assertIsNone(storage.get_user(self.user_id).get("template_id"))
        profile_recovery.finish_recovery(draft)
        self.assertEqual(storage.get_user(self.user_id)["template_id"], draft)

    def test_failed_second_move_restores_first_template_and_presenter(self):
        self.voice.mkdir()
        with self.assertRaises(OSError):
            storage.delete_user(self.user_id)
        self.assertIsNotNone(storage.get_user(self.user_id))
        self.assertEqual(self.face.read_bytes(), b"synthetic face")
        self.assertTrue(self.voice.is_dir())
        self.assertEqual(list(storage.DATABASE_DIR.glob(".template-deletion-*")), [])

    def test_recovery_restores_moves_when_database_transaction_rolled_back(self):
        with self.assertRaisesRegex(RuntimeError, "interrupt"):
            with storage._presenter_database() as connection:
                storage._stage_template_deletion(connection, (("face", self.face),))
                raise RuntimeError("interrupt")
        self.assertFalse(self.face.exists())
        storage.recover_template_deletions()
        self.assertEqual(self.face.read_bytes(), b"synthetic face")

    def test_recovery_purges_moves_after_database_commit(self):
        with storage._presenter_database() as connection:
            connection.execute("DELETE FROM presenters WHERE id = ?", (self.user_id,))
            storage._stage_template_deletion(connection, (("face", self.face),))
        storage.recover_template_deletions()
        self.assertIsNone(storage.get_user(self.user_id))
        self.assertFalse(self.face.exists())
        self.assertEqual(list(storage.DATABASE_DIR.glob(".template-deletion-*")), [])

    def test_active_profile_removal_does_not_depend_on_the_legacy_json(self):
        legacy = storage.USERS_FILE
        legacy.write_text('{"users": []}', encoding="utf-8")
        self.assertIsNotNone(storage.get_user(self.user_id))
        self.assertTrue(storage.delete_user(self.user_id))
        self.assertIsNone(storage.get_user(self.user_id))
        self.assertFalse(self.face.exists())
        self.assertEqual(legacy.read_text(encoding="utf-8"), '{"users": []}')

    def test_readers_can_run_while_a_separate_connection_reserves_writes(self):
        with storage._presenter_database() as connection:
            connection.execute("UPDATE presenters SET metadata = metadata WHERE id = ?", (self.user_id,))
            self.assertEqual(storage.get_user(self.user_id)["id"], self.user_id)
            self.assertEqual([user["id"] for user in storage.list_users()], [self.user_id])
