import sqlite3
import os
import tempfile
import unittest
from contextlib import closing
from pathlib import Path
from unittest.mock import patch

import win32security as security

from modules import biometric_storage, storage
from web_app import create_app


class BiometricMigrationTests(unittest.TestCase):
    def setUp(self):
        root = Path(self.enterContext(tempfile.TemporaryDirectory()))
        self.profile = root / "profile"
        self.profile.mkdir()
        database = root / "database"
        self.enterContext(patch.multiple(storage, DATABASE_DIR=database,
            USERS_FILE=database / "users.json", MODEL_DIR=root / "models",
            FACE_DIR=database / "face_encodings", VOICE_DIR=database / "voice_profiles"))
        self.user = storage.create_user("Test presenter", True)["id"]
        self.face = storage.user_face_path(self.user)
        self.voice = storage.user_voice_path(self.user)
        self.face.write_bytes(b"disposable face file")
        self.voice.write_bytes(b"disposable voice file")
        storage.update_user(self.user, face_enrolled=True, voice_enrolled=True)
        self.real_acl = os.environ.get("TRISENSE_TEST_WINDOWS_ACL") == "1"
        if not self.real_acl:
            self.enterContext(patch.object(security, "SetNamedSecurityInfo"))

    def test_moves_verified_templates_updates_references_and_keeps_files_private(self):
        with storage.lock_presenter_workspace():
            biometric_storage.migrate_biometrics(self.profile)
            biometric_storage.migrate_biometrics(self.profile)
        face, voice = storage.user_face_path(self.user), storage.user_voice_path(self.user)
        self.assertTrue(face.is_relative_to(self.profile))
        self.assertEqual(face.read_bytes(), b"disposable face file")
        self.assertEqual(voice.read_bytes(), b"disposable voice file")
        self.assertFalse(self.face.exists())
        self.assertFalse(self.voice.exists())
        with closing(sqlite3.connect(storage.USERS_FILE.with_suffix(".sqlite3"))) as db:
            self.assertEqual(db.execute("SELECT face_template, voice_template FROM presenters").fetchone(),
                             (str(face), str(voice)))
        if self.real_acl:
            acl = security.GetNamedSecurityInfo(str(face), security.SE_FILE_OBJECT,
                security.DACL_SECURITY_INFORMATION).GetSecurityDescriptorDacl()
        else:
            acl = security.SetNamedSecurityInfo.call_args.args[5]
        self.assertEqual(acl.GetAceCount(), 1)
        client = create_app().test_client()
        self.assertEqual(client.get(f"/static/{face.name}", base_url="http://127.0.0.1").status_code, 404)
        self.assertTrue(storage.delete_user(self.user))
        self.assertFalse(face.exists())
        self.assertFalse(voice.exists())

    def test_interrupted_copy_keeps_originals_and_restarts(self):
        original = biometric_storage._verified_copy

        def interrupt(source, destination):
            if source == self.voice:
                raise OSError("Injected copy failure")
            original(source, destination)

        with storage.lock_presenter_workspace():
            with patch.object(biometric_storage, "_verified_copy", side_effect=interrupt):
                with self.assertRaisesRegex(OSError, "Injected copy failure"):
                    biometric_storage.migrate_biometrics(self.profile)
            self.assertTrue(self.face.is_file())
            self.assertTrue(self.voice.is_file())
            with closing(sqlite3.connect(storage.USERS_FILE.with_suffix(".sqlite3"))) as db:
                self.assertIsNone(db.execute(
                    "SELECT name FROM migrations WHERE name LIKE 'protected-biometrics:%'").fetchone())
            biometric_storage.migrate_biometrics(self.profile)
        self.assertEqual(storage.user_voice_path(self.user).read_bytes(), b"disposable voice file")
