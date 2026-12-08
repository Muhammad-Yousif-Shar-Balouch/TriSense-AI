import json
import math
import os
import re
import sqlite3
import threading
import time
import uuid
import zipfile
import msvcrt
from contextlib import closing, contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any
from xml.etree import ElementTree


ROOT = Path(__file__).resolve().parents[1]
DATABASE_DIR = ROOT / "database"
FACE_DIR = DATABASE_DIR / "face_encodings"
VOICE_DIR = DATABASE_DIR / "voice_profiles"
MODEL_DIR = ROOT / "models"
USERS_FILE = DATABASE_DIR / "users.json"
PERMISSIONS_FILE = DATABASE_DIR / "permissions.json"
SETTINGS_FILE = DATABASE_DIR / "settings.json"
BIOMETRIC_ENROLLMENT_LOCK = threading.RLock()
LOGIN_LOCK_SECONDS = 5 * 60
ACCOUNT_RETENTION_SECONDS = 30 * 24 * 60 * 60


class DuplicateEnrollmentError(ValueError):
    """Raised when a face or voice template belongs to another presenter."""

    def __init__(self) -> None:
        super().__init__(
            "This person is already registered. "
            "Multiple registrations for the same face or voice are not allowed."
        )


class BiometricTemplateError(ValueError):
    """An existing biometric reference or template cannot be verified."""


def ensure_directories() -> None:
    for path in (DATABASE_DIR, FACE_DIR, VOICE_DIR, MODEL_DIR):
        path.mkdir(parents=True, exist_ok=True)


def _read_json(path: Path, default: Any) -> Any:
    ensure_directories()
    if not path.exists():
        return default
    with path.open("r", encoding="utf-8") as file:
        return json.load(file)


def _write_json(path: Path, value: Any) -> None:
    ensure_directories()
    temporary = path.with_suffix(path.suffix + ".tmp")
    with temporary.open("w", encoding="utf-8") as file:
        json.dump(value, file, indent=2, ensure_ascii=False)
        file.flush()
        os.fsync(file.fileno())
    temporary.replace(path)


@contextmanager
def _presenter_database():
    """Open a transaction and import existing JSON user records exactly once."""
    ensure_directories()
    connection = sqlite3.connect(USERS_FILE.with_suffix(".sqlite3"))
    try:
        with connection:
            connection.execute("BEGIN IMMEDIATE")
            connection.execute("""
                CREATE TABLE IF NOT EXISTS presenters (
                    id TEXT PRIMARY KEY,
                    metadata TEXT NOT NULL,
                    face_template TEXT,
                    voice_template TEXT
                )
            """)
            connection.execute("CREATE TABLE IF NOT EXISTS migrations (name TEXT PRIMARY KEY)")
            connection.execute("CREATE TABLE IF NOT EXISTS template_deletions (id TEXT PRIMARY KEY)")
            connection.execute("""CREATE TABLE IF NOT EXISTS activity_log (
                user_id TEXT NOT NULL, occurred REAL NOT NULL, event TEXT NOT NULL
            )""")
            if not any(row[1] == "detail" for row in connection.execute("PRAGMA table_info(activity_log)")):
                connection.execute("ALTER TABLE activity_log ADD COLUMN detail TEXT NOT NULL DEFAULT ''")
            connection.execute("""CREATE TABLE IF NOT EXISTS presentations (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, name TEXT NOT NULL, added REAL NOT NULL
            )""")
            connection.execute("""CREATE TABLE IF NOT EXISTS presentation_sessions (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, deck TEXT NOT NULL, role TEXT NOT NULL,
                mode TEXT NOT NULL, started REAL NOT NULL, touched REAL NOT NULL, ended REAL,
                outcome TEXT NOT NULL, executed INTEGER NOT NULL DEFAULT 0,
                rejected INTEGER NOT NULL DEFAULT 0, discarded INTEGER NOT NULL DEFAULT 0,
                failed INTEGER NOT NULL DEFAULT 0
            )""")
            connection.execute("""CREATE TABLE IF NOT EXISTS presentation_commands (
                session_id TEXT NOT NULL, occurred REAL NOT NULL, command TEXT NOT NULL, outcome TEXT NOT NULL
            )""")
            if not any(row[1] == "latency_ms" for row in connection.execute("PRAGMA table_info(presentation_commands)")):
                connection.execute("ALTER TABLE presentation_commands ADD COLUMN latency_ms REAL")
            connection.execute("""CREATE TABLE IF NOT EXISTS saved_tool_results (
                id TEXT PRIMARY KEY, user_id TEXT NOT NULL, tool TEXT NOT NULL,
                result TEXT NOT NULL, added REAL NOT NULL
            )""")
            connection.execute("""CREATE TABLE IF NOT EXISTS recovery_approvals (
                presenter_id TEXT PRIMARY KEY, digest TEXT NOT NULL, expires REAL NOT NULL,
                administrator_sid TEXT NOT NULL
            )""")
            connection.execute("""CREATE TABLE IF NOT EXISTS recovery_audit (
                occurred REAL NOT NULL, presenter_id TEXT NOT NULL,
                administrator_sid TEXT NOT NULL, event TEXT NOT NULL
            )""")
            imported = connection.execute(
                "SELECT 1 FROM migrations WHERE name = 'users-json'"
            ).fetchone()
            if imported is None:
                for user in _read_json(USERS_FILE, {"users": []})["users"]:
                    _store_presenter(connection, user)
                connection.execute("INSERT INTO migrations VALUES ('users-json')")
            yield connection
    finally:
        connection.close()


def _store_presenter(connection, user):
    user_id = user["id"]
    template_id = user.get("template_id", user_id)
    face = str(user_face_path(template_id)) if user.get("face_enrolled") else None
    voice = str(user_voice_path(template_id)) if user.get("voice_enrolled") else None
    connection.execute("""
        INSERT INTO presenters VALUES (?, ?, ?, ?)
        ON CONFLICT(id) DO UPDATE SET metadata = excluded.metadata,
            face_template = excluded.face_template, voice_template = excluded.voice_template
    """, (user_id, json.dumps(user, ensure_ascii=False), face, voice))


def _find_presenter(connection, user_id):
    record = connection.execute("SELECT metadata FROM presenters WHERE id = ?", (user_id,)).fetchone()
    return json.loads(record[0]) if record is not None else None


@contextmanager
def _presenter_reader():
    ensure_directories()
    with closing(sqlite3.connect(USERS_FILE.with_suffix(".sqlite3"))) as connection:
        schema = connection.execute(
            "SELECT count(*) FROM sqlite_master WHERE type = 'table' AND name IN ('presenters', 'migrations')"
        ).fetchone()[0]
        if schema != 2 or not connection.execute(
            "SELECT 1 FROM migrations WHERE name = 'users-json'"
        ).fetchone():
            with _presenter_database():
                pass
        yield connection


def list_users(*, include_drafts: bool = False) -> list[dict[str, Any]]:
    with _presenter_reader() as connection:
        users = [json.loads(record[0]) for record in connection.execute("SELECT metadata FROM presenters")]
    return [user for user in users if include_drafts or not user.get("enrollment_draft")]


def validate_biometric_references(
    modality: str, excluded_ids: tuple[str | None, ...] = (), *, presenter_id: str | None = None
) -> None:
    """Require all enrolled references to resolve to the files used by the matcher."""
    reference_index, path_for = {
        "face": (2, user_face_path),
        "voice": (3, user_voice_path),
    }[modality]
    with _presenter_reader() as connection:
        query = "SELECT id, metadata, face_template, voice_template FROM presenters"
        records = (connection.execute(query).fetchall() if presenter_id is None
                   else connection.execute(query + " WHERE id = ?", (presenter_id,)).fetchall())
    if presenter_id is not None and not records:
        raise BiometricTemplateError("The enrolled presenter is unavailable.")
    for record in records:
        user = json.loads(record[1])
        if user.get("id") != record[0]:
            raise BiometricTemplateError("A presenter record has an inconsistent internal ID.")
        template_id = user.get("template_id", user["id"])
        if template_id in excluded_ids:
            continue
        if not user.get(f"{modality}_enrolled"):
            if presenter_id is not None:
                raise BiometricTemplateError(f"The selected presenter has no enrolled {modality} template.")
            continue
        reference = record[reference_index]
        expected = path_for(template_id)
        if not reference or Path(reference) != expected or not expected.is_file():
            raise BiometricTemplateError(f"An enrolled {modality} template is missing or incorrectly linked.")


def presenter_activity(user_id: str, offset: int = 0) -> tuple[int, list[tuple[float, str, str]]]:
    with _presenter_database() as connection:
        failed_logins = connection.execute(
            "SELECT COUNT(*) FROM activity_log WHERE user_id = ? AND event = 'login_failed'",
            (user_id,),
        ).fetchone()[0]
        entries = connection.execute(
            "SELECT occurred, event, detail FROM activity_log WHERE user_id = ? "
            "ORDER BY occurred DESC, rowid DESC LIMIT 51 OFFSET ?",
            (user_id, offset),
        ).fetchall()
        return failed_logins, entries


def record_session_end(user_id: str, *, expired: bool = False) -> None:
    with _presenter_database() as connection:
        if _find_presenter(connection, user_id):
            connection.execute("INSERT INTO activity_log (user_id, occurred, event, detail) VALUES (?, ?, ?, ?)",
                               (user_id, time.time(), "session_timeout" if expired else "logout",
                                "Inactivity limit reached" if expired else "Presenter signed out"))


MAX_PRESENTATION_BYTES = 50_000_000


def list_presentations(user_id: str) -> list[tuple[str, str]]:
    with _presenter_database() as connection:
        return connection.execute(
            "SELECT id, name FROM presentations WHERE user_id = ? ORDER BY added DESC, id",
            (user_id,),
        ).fetchall()


def begin_show(user_id, presentation_id, role, mode):
    now = time.time()
    identifier = uuid.uuid4().hex
    with _presenter_database() as db:
        deck = db.execute("SELECT name FROM presentations WHERE id = ? AND user_id = ?",
                          (presentation_id, user_id)).fetchone()
        if not deck:
            raise KeyError("Presentation not found.")
        if db.execute("SELECT 1 FROM presentation_sessions WHERE ended IS NULL").fetchone():
            raise ValueError("A presentation is already running.")
        db.execute("""INSERT INTO presentation_sessions
                   (id,user_id,deck,role,mode,started,touched,outcome) VALUES (?,?,?,?,?,?,?,?)""",
                   (identifier, user_id, deck[0], role, mode, now, now, "running"))
        db.execute("INSERT INTO activity_log VALUES (?, ?, ?, ?)",
                   (user_id, now, "presentation_started", f"Control mode: {mode}"))
    return identifier


def record_show_command(identifier, command, outcome, *, latency_ms=None):
    if outcome not in {"executed", "rejected", "discarded", "failed"}:
        raise ValueError("Invalid command outcome.")
    now = time.time()
    with _presenter_database() as db:
        row = db.execute("SELECT user_id FROM presentation_sessions WHERE id = ? AND ended IS NULL",
                         (identifier,)).fetchone()
        if row:
            db.execute("INSERT INTO presentation_commands VALUES (?,?,?,?,?)",
                       (identifier, now, command, outcome, latency_ms))
            db.execute(f"UPDATE presentation_sessions SET {outcome}={outcome}+1, touched=? WHERE id=?",
                       (now, identifier))
            db.execute("INSERT INTO activity_log VALUES (?,?,?,?)", (row[0], now, f"command_{outcome}", command))


def touch_show(identifier, now):
    with _presenter_database() as db:
        db.execute("UPDATE presentation_sessions SET touched = MAX(touched, ?) WHERE id = ? AND ended IS NULL",
                   (now, identifier))


def finish_show(identifier, outcome):
    now = time.time()
    with _presenter_database() as db:
        row = db.execute("SELECT user_id FROM presentation_sessions WHERE id=? AND ended IS NULL",
                         (identifier,)).fetchone()
        if row:
            db.execute("UPDATE presentation_sessions SET ended=MAX(started,?), outcome=? WHERE id=?",
                       (now, outcome, identifier))
            db.execute("INSERT INTO activity_log (user_id, occurred, event, detail) VALUES (?,?,?,?)",
                       (row[0], now, f"presentation_{outcome}", outcome.replace("_", " ")))


def recover_shows():
    with _presenter_database() as db:
        db.execute("""INSERT INTO activity_log (user_id, occurred, event, detail)
                   SELECT user_id, touched, 'presentation_interrupted', 'Recovered open session at startup'
                   FROM presentation_sessions WHERE ended IS NULL""")
        db.execute("""UPDATE presentation_sessions SET ended=MAX(started,touched), outcome='interrupted'
                   WHERE ended IS NULL""")


def show_history(user_id):
    with _presenter_database() as db:
        db.row_factory = sqlite3.Row
        return db.execute("""SELECT * FROM presentation_sessions WHERE user_id=? AND ended IS NOT NULL
                          ORDER BY ended DESC, id""", (user_id,)).fetchall()


def show_details(user_id, identifier, *, delete=False):
    with _presenter_database() as db:
        db.row_factory = sqlite3.Row
        row = db.execute("SELECT * FROM presentation_sessions WHERE user_id=? AND id=? AND ended IS NOT NULL",
                         (user_id, identifier)).fetchone()
        if row and delete:
            db.execute("DELETE FROM presentation_commands WHERE session_id=?", (identifier,))
            db.execute("DELETE FROM presentation_sessions WHERE id=? AND user_id=?", (identifier, user_id))
        return row


def history_entries(user_id):
    with _presenter_database() as db:
        return db.execute("""SELECT id, deck, ended, 'presentation' FROM presentation_sessions
            WHERE user_id=? AND ended IS NOT NULL
            UNION ALL
            SELECT id, tool, added, 'tool' FROM saved_tool_results WHERE user_id=?
            ORDER BY 3 DESC, 1""", (user_id, user_id)).fetchall()


def show_commands(user_id, identifier):
    with _presenter_database() as db:
        return db.execute("""SELECT c.occurred,c.command,c.outcome,c.latency_ms FROM presentation_commands c
            JOIN presentation_sessions s ON s.id=c.session_id WHERE s.user_id=? AND s.id=?
            ORDER BY c.occurred, c.rowid""", (user_id, identifier)).fetchall()


def show_analytics(user_id):
    with _presenter_database() as db:
        return db.execute("""SELECT COUNT(*), COALESCE(SUM(ended-started),0),
            COALESCE(AVG(ended-started),0), COALESCE(SUM(mode='voice'),0),
            COALESCE(SUM(mode='gesture'),0), COALESCE(SUM(executed),0),
            COALESCE(SUM(rejected),0), COALESCE(SUM(discarded),0),
            COALESCE(SUM(failed),0) FROM presentation_sessions
            WHERE user_id=? AND ended IS NOT NULL""", (user_id,)).fetchone()


def save_tool_result(user_id: str, tool: str, result) -> None:
    with _presenter_database() as connection:
        connection.execute("INSERT INTO saved_tool_results VALUES (?, ?, ?, ?, ?)",
                           (uuid.uuid4().hex, user_id, tool, json.dumps(result), time.time()))
        connection.execute("INSERT INTO activity_log (user_id, occurred, event, detail) VALUES (?, ?, ?, ?)",
                           (user_id, time.time(), "tool_result_saved", "Generated result added to History"))


def saved_tool_results(user_id: str) -> list[tuple[str, str]]:
    with _presenter_database() as connection:
        return connection.execute(
            "SELECT id, tool FROM saved_tool_results WHERE user_id = ? ORDER BY added DESC, id",
            (user_id,),
        ).fetchall()


def get_tool_result(user_id: str, result_id: str):
    with _presenter_database() as connection:
        row = connection.execute(
            "SELECT tool, result FROM saved_tool_results WHERE user_id = ? AND id = ?",
            (user_id, result_id),
        ).fetchone()
    return (row[0], json.loads(row[1])) if row else None


def delete_tool_result(user_id: str, result_id: str) -> bool:
    with _presenter_database() as connection:
        return bool(connection.execute(
            "DELETE FROM saved_tool_results WHERE user_id = ? AND id = ?",
            (user_id, result_id),
        ).rowcount)


def record_tool_generation(user_id: str) -> None:
    with _presenter_database() as connection:
        connection.execute("INSERT INTO activity_log (user_id, occurred, event, detail) VALUES (?, ?, ?, ?)",
                           (user_id, time.time(), "tool_generated", "Role tool returned a result"))


def save_presentation(user_id: str, name: str, stream) -> str:
    if (not name or len(name) > 240 or not name.isprintable()
            or Path(name).name != name or Path(name).suffix.lower() != ".pptx"):
        raise ValueError("Choose a PowerPoint .pptx file.")
    directory = DATABASE_DIR / "presentations"
    directory.mkdir(exist_ok=True)
    presentation_id = uuid.uuid4().hex
    temporary = directory / f"{presentation_id}.upload"
    destination = directory / f"{presentation_id}.pptx"
    try:
        with temporary.open("xb") as output:
            total = 0
            while chunk := stream.read(64 * 1024):
                total += len(chunk)
                if total > MAX_PRESENTATION_BYTES:
                    raise ValueError("Presentations must be 50 MB or smaller.")
                output.write(chunk)
        try:
            with zipfile.ZipFile(temporary) as package:
                names = set(package.namelist())
                if not {"[Content_Types].xml", "_rels/.rels", "ppt/presentation.xml"} <= names:
                    raise ValueError("The file is not a PowerPoint presentation.")
                if len(package.infolist()) > 10_000 or sum(item.file_size for item in package.infolist()) > 250_000_000:
                    raise ValueError("The presentation expands beyond the supported package limits.")
                roots = {
                    "[Content_Types].xml": "{http://schemas.openxmlformats.org/package/2006/content-types}Types",
                    "_rels/.rels": "{http://schemas.openxmlformats.org/package/2006/relationships}Relationships",
                    "ppt/presentation.xml": "{http://schemas.openxmlformats.org/presentationml/2006/main}presentation",
                }
                for member, expected in roots.items():
                    with package.open(member) as source:
                        document = source.read(2_000_001)
                    if (len(document) > 2_000_000 or b"\x00" in document or b"<!DOCTYPE" in document.upper()
                            or ElementTree.fromstring(document).tag != expected):
                        raise ValueError("The presentation has invalid package metadata.")
                if package.testzip() is not None:
                    raise ValueError("The presentation contains damaged data.")
        except (zipfile.BadZipFile, RuntimeError, NotImplementedError, ElementTree.ParseError) as error:
            raise ValueError("The presentation is damaged or uses an unsupported archive format.") from error
        with _presenter_database() as connection:
            user = _find_presenter(connection, user_id)
            if not user or user.get("enrollment_draft"):
                raise KeyError("The presenter profile was removed.")
            temporary.replace(destination)
            connection.execute("INSERT INTO presentations VALUES (?, ?, ?, ?)",
                               (presentation_id, user_id, name, time.time()))
            connection.execute("INSERT INTO activity_log (user_id, occurred, event, detail) VALUES (?, ?, ?, ?)",
                               (user_id, time.time(), "presentation_uploaded", "Validated PPTX stored"))
    except BaseException:
        destination.unlink(missing_ok=True)
        raise
    finally:
        temporary.unlink(missing_ok=True)
    return presentation_id


def recover_presentation_uploads() -> None:
    directory = DATABASE_DIR / "presentations"
    with _presenter_database() as connection:
        published = {row[0] for row in connection.execute("SELECT id FROM presentations")}
        for path in directory.glob("*"):
            if re.fullmatch(r"[a-f0-9]{32}\.(upload|pptx)", path.name) and (
                    path.suffix == ".upload" or path.stem not in published):
                path.unlink(missing_ok=True)


def get_user(user_id: str) -> dict[str, Any] | None:
    with _presenter_reader() as connection:
        return _find_presenter(connection, user_id)


def disable_presenter(user_id: str, now: float | None = None) -> None:
    """Disable sign-in immediately and retain the original purge deadline."""
    current = time.time() if now is None else now
    with _presenter_database() as connection:
        user = _find_presenter(connection, user_id)
        if user is None or user.get("enrollment_draft"):
            raise KeyError("No published presenter profile exists.")
        if "disabled_at" not in user:
            user["disabled_at"] = current
            _store_presenter(connection, user)
            connection.execute("INSERT INTO activity_log (user_id, occurred, event, detail) VALUES (?, ?, ?, ?)",
                               (user_id, current, "account_disabled", "Deletion verified and account disabled"))
            connection.execute("DELETE FROM recovery_approvals WHERE presenter_id = ?", (user_id,))


def purge_disabled_presenters(now: float | None = None) -> int:
    current = time.time() if now is None else now
    due = [user["id"] for user in list_users()
           if "disabled_at" in user and current - user["disabled_at"] >= ACCOUNT_RETENTION_SECONDS]
    return sum(delete_user(user_id) for user_id in due)


def create_user(name: str, consent_given: bool = False, *, enrollment_draft: bool = False) -> dict[str, Any]:
    if not consent_given:
        raise ValueError("Presenter consent is required before creating a biometric profile.")
    name = name.strip()
    if not name or len(name) > 80:
        raise ValueError("Enter a name between 1 and 80 characters.")
    if any(ord(character) < 32 for character in name):
        raise ValueError("The name contains unsupported control characters.")
    user = {
        "id": uuid.uuid4().hex,
        "name": name,
        "biometric_consent": True,
        "consent_recorded_at": datetime.now(timezone.utc).isoformat(),
        "face_enrolled": False,
        "voice_enrolled": False,
        "enrollment_draft": enrollment_draft,
        "domain": None,
        "role": None,
    }
    with _presenter_database() as connection:
        for record in connection.execute("SELECT metadata FROM presenters"):
            if json.loads(record[0])["name"].strip().casefold() == name.casefold():
                raise ValueError("That display name already exists. Select the existing profile or enter another name.")
        _store_presenter(connection, user)
    return user


def update_user(user_id: str, **changes: Any) -> dict[str, Any]:
    if "id" in changes:
        raise ValueError("A presenter's internal ID cannot be changed.")
    with _presenter_database() as connection:
        user = _find_presenter(connection, user_id)
        if user is None:
            raise KeyError(f"No registered user has id {user_id}.")
        user.update(changes)
        if (user.get("enrollment_draft") and not user.get("recovery_target")
                and user.get("face_enrolled") and user.get("voice_enrolled")):
            user["enrollment_draft"] = False
            connection.execute(
                "INSERT INTO activity_log (user_id, occurred, event, detail) VALUES (?, ?, ?, ?)",
                (user_id, time.time(), "registration_completed", "Face and voice enrollment completed"),
            )
        _store_presenter(connection, user)
        return user


def publish_replacement(user_id: str, previous: str, draft_id: str, modality: str,
                        voice_version: int) -> None:
    """Publish staged templates and the success event in one SQLite transaction."""
    if modality not in {"face", "voice"} or draft_id == previous:
        raise ValueError("Invalid biometric replacement.")
    with BIOMETRIC_ENROLLMENT_LOCK:
        try:
            with _presenter_database() as connection:
                user = _find_presenter(connection, user_id)
                draft = _find_presenter(connection, draft_id)
                if (not user or user.get("enrollment_draft") or "disabled_at" in user
                        or user.get("template_id", user_id) != previous
                        or not draft or not draft.get("enrollment_draft")):
                    raise PermissionError("The profile changed. Start verification again.")
                if not all(path.is_file() for path in (user_face_path(draft_id), user_voice_path(draft_id))):
                    raise ValueError("The replacement templates are incomplete.")
                _stage_template_deletion(connection, (
                    ("face", user_face_path(previous)), ("voice", user_voice_path(previous)),
                ))
                user.update(template_id=draft_id, voice_template_version=voice_version)
                _store_presenter(connection, user)
                connection.execute("DELETE FROM presenters WHERE id = ?", (draft_id,))
                connection.execute("INSERT INTO activity_log VALUES (?, ?, ?, ?)",
                                   (user_id, time.time(), "biometric_reenrolled", modality))
        finally:
            recover_template_deletions()


def rename_presenter(user_id: str, name: str) -> None:
    name = name.strip()
    if not name or len(name) > 80 or not name.isprintable():
        raise ValueError("Enter a display name of 1–80 printable characters.")
    with _presenter_database() as connection:
        user = _find_presenter(connection, user_id)
        if user is None or user.get("enrollment_draft"):
            raise KeyError("The presenter profile was removed.")
        if user["name"] == name:
            return
        for record in connection.execute("SELECT metadata FROM presenters WHERE id != ?", (user_id,)):
            if json.loads(record[0])["name"].strip().casefold() == name.casefold():
                raise ValueError("That display name already exists.")
        user["name"] = name
        _store_presenter(connection, user)
        connection.execute("INSERT INTO activity_log (user_id, occurred, event, detail) VALUES (?, ?, ?, ?)",
                           (user_id, time.time(), "display_name_changed", "Presenter updated display name"))


def login_lock_remaining(user: dict[str, Any], now: float | None = None) -> int:
    current = time.time() if now is None else now
    locked_until = float(user.get("login_locked_until", 0))
    return max(0, math.ceil(locked_until - current))


BROWSER_ROLES = ("Student", "Teacher/Professor", "Employee", "Manager")


def refresh_login_lock(user_id: str, now: float | None = None) -> int:
    """Clear and audit an expired lock when authentication next checks the account."""
    current = time.time() if now is None else now
    with _presenter_database() as connection:
        user = _find_presenter(connection, user_id)
        if user is None or "disabled_at" in user:
            raise PermissionError("This presenter account is unavailable.")
        remaining = login_lock_remaining(user, current)
        if not remaining and user.get("login_locked_until"):
            user.update(login_failures=0, login_locked_until=0)
            _store_presenter(connection, user)
            connection.execute(
                "INSERT INTO activity_log (user_id, occurred, event, detail) VALUES (?, ?, ?, ?)",
                (user_id, current, "account_unlocked", "Login lock expired"),
            )
        return remaining


def select_browser_role(user_id: str, role: str, now: float | None = None) -> int:
    if role not in BROWSER_ROLES:
        raise ValueError("Choose one of the listed roles.")
    current = time.time() if now is None else now
    with _presenter_database() as connection:
        user = _find_presenter(connection, user_id)
        if not user or user.get("enrollment_draft"):
            raise KeyError("The presenter profile was removed.")
        previous = user.get("browser_role")
        until = user.get("browser_role_locked_until", 0)
        remaining = max(0, math.ceil(until - current))
        if remaining and role != previous:
            return remaining
        changes = 0 if until and not remaining else user.get("browser_role_changes", 0)
        if previous and previous != role:
            changes += 1
        user.update(browser_role=role, browser_role_changes=changes,
                    browser_role_locked_until=(until if remaining else
                                               current + 300 if changes == 3 else 0))
        _store_presenter(connection, user)
        if previous and previous != role:
            connection.execute(
                "INSERT INTO activity_log (user_id, occurred, event, detail) VALUES (?, ?, ?, ?)",
                (user_id, current, "role_changed", role),
            )
        return 0


def record_unknown_login() -> None:
    with _presenter_database() as connection:
        connection.execute("INSERT INTO activity_log (user_id, occurred, event, detail) VALUES (?, ?, ?, ?)",
                           ("", time.time(), "login_unknown_account", "No matching presenter account"))


def record_login_outcome(user_id: str, verified: bool, now: float | None = None) -> int:
    """Persist the lockout counter in the same transaction as the attempt."""
    current = time.time() if now is None else now
    with _presenter_database() as connection:
        user = _find_presenter(connection, user_id)
        if user is None:
            raise KeyError("The presenter profile was removed.")
        if "disabled_at" in user:
            raise PermissionError("This presenter account is disabled.")
        remaining = login_lock_remaining(user, current)
        if remaining:
            return remaining
        events = ["login_succeeded" if verified else "login_failed"]
        if user.get("login_locked_until"):
            events.insert(0, "account_unlocked")
        failures = 0
        if not verified:
            failures = 1 if user.get("login_locked_until") else int(user.get("login_failures", 0)) + 1
        user["login_failures"] = failures
        user["login_locked_until"] = current + LOGIN_LOCK_SECONDS if failures >= 3 else 0
        user["login_lock_duration_seconds"] = LOGIN_LOCK_SECONDS
        _store_presenter(connection, user)
        if failures >= 3:
            events.append("account_locked")
        connection.executemany("INSERT INTO activity_log (user_id, occurred, event, detail) VALUES (?, ?, ?, ?)",
                               ((user_id, current, event, {
                                   "login_succeeded": "Presenter verification passed",
                                   "login_failed": "Presenter verification failed",
                                   "account_unlocked": "Login lock expired",
                                   "account_locked": "Failed-attempt limit reached",
                               }[event]) for event in events))
        return login_lock_remaining(user, current)


def _recover_template_deletions(connection: sqlite3.Connection) -> None:
    """Restore uncommitted template moves and finish committed deletions."""
    def restore(staging, destination, operation_id):
        committed = connection.execute(
            "SELECT 1 FROM template_deletions WHERE id = ?", (operation_id,)
        ).fetchone()
        for template in staging.iterdir():
            if committed:
                template.unlink()
            else:
                path = destination / template.name
                if path.exists():
                    raise FileExistsError(f"Cannot restore template over {path.name}.")
                template.rename(path)
        staging.rmdir()

    destinations = (("face", FACE_DIR), ("voice", VOICE_DIR),
                    ("presentation", DATABASE_DIR / "presentations"))
    # Recognize deletion journals written by earlier releases.
    for operation in DATABASE_DIR.glob(".template-deletion-*"):
        for kind, destination in destinations:
            staging = operation / kind
            if staging.is_dir():
                restore(staging, destination, operation.name.removeprefix(".template-deletion-"))
        operation.rmdir()
    for _, destination in destinations:
        for staging in destination.glob(".template-deletion-*"):
            restore(staging, destination, staging.name.removeprefix(".template-deletion-"))
    connection.execute("DELETE FROM template_deletions")


def recover_template_deletions() -> None:
    with BIOMETRIC_ENROLLMENT_LOCK, _presenter_database() as connection:
        _recover_template_deletions(connection)


def lock_presenter_workspace():
    """Keep one application process responsible for enrollment and startup cleanup."""
    ensure_directories()
    lease = (DATABASE_DIR / ".presenter-workspace.lock").open("a+b")
    try:
        lease.seek(0)
        msvcrt.locking(lease.fileno(), msvcrt.LK_NBLCK, 1)
    except OSError as error:
        lease.close()
        raise OSError("Cannot lock presenter data. Close any other TriSense AI window or server and retry.") from error
    return lease


def recover_enrollment_drafts() -> int:
    """Discard unpublished enrollments while the caller holds the workspace lock."""
    recover_template_deletions()
    abandoned = [
        user["id"] for user in list_users(include_drafts=True)
        if user.get("enrollment_draft") is True
    ]
    return sum(delete_user(user_id, draft_only=True) for user_id in abandoned)


def _stage_template_deletion(connection: sqlite3.Connection, templates) -> None:
    operation_id = uuid.uuid4().hex
    for _, path in templates:
        if not path.exists():
            continue
        if not path.is_file():
            raise OSError(f"Expected a biometric template file at {path.name}.")
        staging = path.parent / f".template-deletion-{operation_id}"
        staging.mkdir(parents=True, exist_ok=True)
        path.rename(staging / path.name)
    connection.execute("INSERT INTO template_deletions VALUES (?)", (operation_id,))


def delete_user(user_id: str, *, draft_only: bool = False) -> bool:
    """Remove a presenter and that identity's biometric templates."""
    user_face_path(user_id)  # Validate before querying or deriving template paths.
    with BIOMETRIC_ENROLLMENT_LOCK:
        recover_template_deletions()
        try:
            with _presenter_database() as connection:
                user = _find_presenter(connection, user_id)
                removed = user is not None and (not draft_only or user.get("enrollment_draft") is True)
                if removed:
                    if "disabled_at" in user and USERS_FILE.exists():
                        original = _read_json(USERS_FILE, {"users": []})
                        retained = [row for row in original["users"] if row.get("id") != user_id]
                        if len(retained) != len(original["users"]):
                            original["users"] = retained
                            _write_json(USERS_FILE, original)
                    template_id = user.get("template_id", user_id)
                    face = user_face_path(template_id)
                    voice = user_voice_path(template_id)
                    connection.execute("DELETE FROM presenters WHERE id = ?", (user_id,))
                    connection.execute("DELETE FROM activity_log WHERE user_id = ?", (user_id,))
                    connection.execute("DELETE FROM saved_tool_results WHERE user_id = ?", (user_id,))
                    connection.execute("""DELETE FROM presentation_commands WHERE session_id IN
                                       (SELECT id FROM presentation_sessions WHERE user_id=?)""", (user_id,))
                    connection.execute("DELETE FROM presentation_sessions WHERE user_id=?", (user_id,))
                    connection.execute("DELETE FROM recovery_approvals WHERE presenter_id = ?", (user_id,))
                    connection.execute("DELETE FROM recovery_audit WHERE presenter_id = ?", (user_id,))
                    if user.get("recovery_target"):
                        connection.execute("INSERT INTO recovery_audit VALUES (?, ?, ?, 'discarded')", (
                            time.time(), user["recovery_target"], user["recovery_administrator"],
                        ))
                    templates = [("face", face), ("voice", voice)]
                    templates.extend(
                        ("presentation", DATABASE_DIR / "presentations" / f"{row[0]}.pptx")
                        for row in connection.execute(
                            "SELECT id FROM presentations WHERE user_id = ?", (user_id,)))
                    connection.execute("DELETE FROM presentations WHERE user_id = ?", (user_id,))
                    if user.get("enrollment_draft") is True:
                        templates.extend((
                            ("face", face.with_suffix(".tmp.yml")),
                            ("voice", voice.with_suffix(".tmp.npy")),
                        ))
                    _stage_template_deletion(connection, templates)
        finally:
            recover_template_deletions()
    return bool(removed)


def clear_registered_presenters() -> int:
    """Remove registered presenters and all locally stored biometric templates."""
    with BIOMETRIC_ENROLLMENT_LOCK:
        recover_template_deletions()
        try:
            with _presenter_database() as connection:
                removed = connection.execute("DELETE FROM presenters").rowcount
                connection.execute("DELETE FROM activity_log")
                connection.execute("DELETE FROM saved_tool_results")
                connection.execute("DELETE FROM presentation_commands")
                connection.execute("DELETE FROM presentation_sessions")
                presentations = [
                    ("presentation", DATABASE_DIR / "presentations" / f"{row[0]}.pptx")
                    for row in connection.execute("SELECT id FROM presentations")
                ]
                connection.execute("DELETE FROM presentations")
                templates = (
                    (kind, path)
                    for kind, directory, pattern in (
                        ("face", FACE_DIR, "*.yml"), ("voice", VOICE_DIR, "*.npy")
                    )
                    for path in directory.glob(pattern)
                    if path.is_file()
                )
                _stage_template_deletion(connection, (*templates, *presentations))
        finally:
            recover_template_deletions()
    return removed


def user_face_path(user_id: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", user_id):
        raise ValueError("Invalid user identifier.")
    return FACE_DIR / f"{user_id}.yml"


def user_voice_path(user_id: str) -> Path:
    if not re.fullmatch(r"[a-f0-9]{32}", user_id):
        raise ValueError("Invalid user identifier.")
    return VOICE_DIR / f"{user_id}.npy"


def load_settings() -> dict[str, Any]:
    try:
        settings = _read_json(SETTINGS_FILE, {})
    except (OSError, ValueError) as error:
        raise ValueError(f"Cannot read {SETTINGS_FILE.name}: {error}") from error
    if type(settings) is not dict:
        raise ValueError(f"{SETTINGS_FILE.name} must contain a JSON object.")
    defaults = {
        "face_distance_threshold": 65.0,
        "voice_similarity_threshold": 0.65,
        "voice_command_similarity_threshold": 0.45,
        "face_samples_required": 10,
        "gesture_stable_frames": 6,
        "gesture_cooldown_seconds": 2.0,
        "camera_index": 0,
        "require_face_identity_for_gestures": True,
        "gesture_requires_hand_near_face": True,
    }
    defaults.update(settings)
    for name in (
        "require_face_identity_for_gestures",
        "gesture_requires_hand_near_face", "camera_preview_enabled", "push_to_talk",
    ):
        if name in defaults and type(defaults[name]) is not bool:
            raise ValueError(f"{SETTINGS_FILE.name}: {name} must be true or false.")
    for name, minimum in (("face_samples_required", 1), ("gesture_stable_frames", 1), ("camera_index", 0)):
        if type(defaults[name]) is not int or defaults[name] < minimum:
            raise ValueError(f"{SETTINGS_FILE.name}: {name} must be an integer of at least {minimum}.")
    for name, minimum, maximum in (
        ("face_distance_threshold", 0.0, math.inf),
        ("voice_similarity_threshold", -1.0, 1.0),
        ("voice_command_similarity_threshold", -1.0, 1.0),
        ("gesture_cooldown_seconds", 0.0, math.inf),
        ("voice_confidence_threshold", 0.0, 1.0),
    ):
        if name not in defaults:
            continue
        value = defaults[name]
        if type(value) not in (int, float) or not minimum <= value <= maximum or not math.isfinite(value):
            raise ValueError(f"{SETTINGS_FILE.name}: {name} is outside its valid range.")
        if value == 0 and name in {"face_distance_threshold", "voice_confidence_threshold"}:
            raise ValueError(f"{SETTINGS_FILE.name}: {name} must be positive.")
    for name in ("voice_command_model_path", "voice_wake_word", "last_control_mode"):
        if name in defaults and not isinstance(defaults[name], str):
            raise ValueError(f"{SETTINGS_FILE.name}: {name} must be text.")
    return defaults


def save_settings(changes: dict[str, Any]) -> None:
    """Persist UI preferences alongside the existing settings."""
    settings = _read_json(SETTINGS_FILE, {})
    settings.update(changes)
    _write_json(SETTINGS_FILE, settings)


def load_permissions() -> dict[str, Any]:
    return _read_json(PERMISSIONS_FILE, {})
