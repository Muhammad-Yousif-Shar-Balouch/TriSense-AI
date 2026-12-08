"""Administrator-approved recovery with an isolated biometric enrollment draft."""

import hashlib
import hmac
import secrets
import time
import uuid
import winreg
from datetime import datetime, timezone

import win32api
import win32con
import win32security
from win32com.shell import shell

from modules.storage import (
    BIOMETRIC_ENROLLMENT_LOCK, _find_presenter, _presenter_database,
    _stage_template_deletion, _store_presenter, recover_template_deletions,
    user_face_path, user_voice_path,
)

POLICY_KEY = r"SOFTWARE\TriSenseAI"
APPROVAL_SECONDS = 900


def _designated_administrator() -> str:
    if not shell.IsUserAnAdmin():
        raise PermissionError("An elevated Windows administrator must authorize recovery.")
    token = win32security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        sid = win32security.ConvertSidToStringSid(
            win32security.GetTokenInformation(token, win32security.TokenUser)[0]
        )
    finally:
        token.Close()
    try:
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, POLICY_KEY, 0,
                            winreg.KEY_READ | winreg.KEY_WOW64_64KEY) as key:
            allowed, kind = winreg.QueryValueEx(key, "RecoveryAdministrators")
    except FileNotFoundError as error:
        raise PermissionError("No designated recovery administrators are configured.") from error
    if kind != winreg.REG_MULTI_SZ or sid not in allowed:
        raise PermissionError("This Windows account is not a designated recovery administrator.")
    return sid


def _audit(connection, target: str, administrator: str, event: str) -> None:
    connection.execute("INSERT INTO recovery_audit VALUES (?, ?, ?, ?)",
                       (time.time(), target, administrator, event))


def issue_approval(target: str) -> str:
    administrator = _designated_administrator()
    code = secrets.token_urlsafe(32)
    with _presenter_database() as connection:
        user = _find_presenter(connection, target)
        if not user or user.get("enrollment_draft"):
            raise ValueError("Choose a published presenter profile ID.")
        connection.execute("INSERT OR REPLACE INTO recovery_approvals VALUES (?, ?, ?, ?)",
                           (target, hashlib.sha256(code.encode()).hexdigest(),
                            time.time() + APPROVAL_SECONDS, administrator))
        _audit(connection, target, administrator, "issued")
    return code


def begin_recovery(target: str, code: str) -> dict:
    if len(code) != 43 or not code.isascii():
        raise PermissionError("Recovery approval is invalid or expired.")
    digest = hashlib.sha256(code.encode()).hexdigest()
    with _presenter_database() as connection:
        approval = connection.execute(
            "SELECT digest, expires, administrator_sid FROM recovery_approvals WHERE presenter_id = ?",
            (target,),
        ).fetchone()
        user = _find_presenter(connection, target)
        if (not user or user.get("enrollment_draft") or not approval
                or approval[1] <= time.time() or not hmac.compare_digest(digest, approval[0])):
            raise PermissionError("Recovery approval is invalid or expired.")
        draft = {
            "id": uuid.uuid4().hex, "name": user["name"], "enrollment_draft": True,
            "face_enrolled": False, "voice_enrolled": False,
            "recovery_target": target, "recovery_administrator": approval[2],
            "recovery_expires": time.time() + APPROVAL_SECONDS,
            "recovery_previous_template": user.get("template_id", target),
        }
        connection.execute("DELETE FROM recovery_approvals WHERE presenter_id = ?", (target,))
        _store_presenter(connection, draft)
        _audit(connection, target, approval[2], "redeemed")
        return draft


def finish_recovery(draft_id: str) -> None:
    with BIOMETRIC_ENROLLMENT_LOCK:
        try:
            with _presenter_database() as connection:
                draft = _find_presenter(connection, draft_id)
                if not draft or not draft.get("enrollment_draft") or not draft.get("recovery_target"):
                    raise PermissionError("No authorized recovery enrollment is active.")
                target = draft["recovery_target"]
                user = _find_presenter(connection, target)
                previous = draft["recovery_previous_template"]
                if (draft["recovery_expires"] <= time.time() or not user
                        or user.get("enrollment_draft") or user.get("template_id", target) != previous):
                    raise PermissionError("The recovery enrollment expired or the profile changed.")
                if not all((draft.get("face_enrolled"), draft.get("voice_enrolled"),
                            user_face_path(draft_id).is_file(), user_voice_path(draft_id).is_file())):
                    raise ValueError("Capture both replacement biometrics first.")
                _stage_template_deletion(connection, (
                    ("face", user_face_path(previous)), ("voice", user_voice_path(previous)),
                ))
                user.update(template_id=draft_id, face_enrolled=True, voice_enrolled=True,
                            voice_template_version=draft["voice_template_version"],
                            biometric_consent=True, consent_recorded_at=datetime.now(timezone.utc).isoformat(),
                            login_failures=0, login_locked_until=0)
                _store_presenter(connection, user)
                connection.execute("DELETE FROM presenters WHERE id = ?", (draft_id,))
                connection.execute("DELETE FROM recovery_approvals WHERE presenter_id = ?", (target,))
                _audit(connection, target, draft["recovery_administrator"], "completed")
        finally:
            recover_template_deletions()


def main() -> None:
    raise SystemExit("Administrator-assisted biometric recovery is unavailable in the SRS release.")


if __name__ == "__main__":
    main()
