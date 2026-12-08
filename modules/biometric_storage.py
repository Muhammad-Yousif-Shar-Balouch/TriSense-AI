"""Migration of face and voice templates into a private Windows profile folder."""

import hashlib
import os
import re
import shutil
import stat
from pathlib import Path

import ntsecuritycon
import pywintypes
import win32api
import win32con
import win32security as security

from modules import storage


def _refuse_reparse_point(path: Path) -> None:
    try:
        info = path.lstat()
    except FileNotFoundError:
        return
    if info.st_file_attributes & stat.FILE_ATTRIBUTE_REPARSE_POINT:
        raise OSError(f"Biometric storage cannot use a redirected item: {path.name}")


def _protect_directory(directory: Path) -> None:
    _refuse_reparse_point(directory)
    directory.mkdir(exist_ok=True)
    token = security.OpenProcessToken(win32api.GetCurrentProcess(), win32con.TOKEN_QUERY)
    try:
        sid = security.GetTokenInformation(token, security.TokenUser)[0]
        acl = security.ACL()
        acl.AddAccessAllowedAceEx(
            security.ACL_REVISION,
            security.OBJECT_INHERIT_ACE | security.CONTAINER_INHERIT_ACE,
            ntsecuritycon.FILE_ALL_ACCESS,
            sid,
        )
        security.SetNamedSecurityInfo(
            str(directory), security.SE_FILE_OBJECT,
            security.DACL_SECURITY_INFORMATION | security.PROTECTED_DACL_SECURITY_INFORMATION,
            None, None, acl, None,
        )
    except pywintypes.error as error:
        raise OSError(f"Windows could not protect the biometric folder {directory.name}.") from error
    finally:
        token.Close()


def _verified_copy(source: Path, destination: Path) -> None:
    _refuse_reparse_point(source)
    _refuse_reparse_point(destination)
    temporary = destination.with_suffix(destination.suffix + ".migrating")
    _refuse_reparse_point(temporary)

    def digest(path):
        with path.open("rb") as file:
            return hashlib.file_digest(file, "sha256").digest()

    if destination.exists():
        if digest(source) != digest(destination):
            raise OSError(f"Conflicting biometric copies for {source.name}. Both copies were kept.")
        return
    with source.open("rb") as incoming, temporary.open("wb") as outgoing:
        shutil.copyfileobj(incoming, outgoing)
        outgoing.flush()
        os.fsync(outgoing.fileno())
    if digest(source) != digest(temporary):
        raise OSError(f"Could not verify the copied biometric file {source.name}.")
    temporary.replace(destination)


def migrate_biometrics(profile_directory: Path | None = None) -> None:
    """Run under the presenter workspace lock, before any biometric operation."""
    if profile_directory is None:
        profile_directory = Path.home() / "AppData" / "Local"
        if not profile_directory.resolve().is_relative_to(Path.home().resolve()):
            raise OSError("The local biometric folder must be inside the Windows user profile.")
    profile_directory = profile_directory.resolve(strict=True)
    store_id = hashlib.sha256(
        os.path.normcase(str(storage.DATABASE_DIR.resolve())).encode()
    ).hexdigest()[:24]
    root = profile_directory / f"TriSenseAI-{store_id}"
    destinations = (root / "face_encodings", root / "voice_profiles")
    sources = (storage.FACE_DIR, storage.VOICE_DIR)
    marker = f"protected-biometrics:{root}"
    with storage.BIOMETRIC_ENROLLMENT_LOCK:
        with storage._presenter_database() as connection:
            previous = connection.execute(
                "SELECT name FROM migrations WHERE name LIKE 'protected-biometrics:%'"
            ).fetchone()
            if previous and previous[0] != marker:
                raise OSError("The presenter store belongs to a different Windows biometric directory.")
            if not previous:
                storage._recover_template_deletions(connection)

        _protect_directory(root)
        copies = []
        for source, destination, extension in zip(sources, destinations, ("yml", "npy")):
            _protect_directory(destination)
            if source == destination:
                continue
            _refuse_reparse_point(source)
            for candidate in source.glob(f"*.{extension}"):
                if re.fullmatch(rf"[0-9a-f]{{32}}(?:\.tmp)?\.{extension}", candidate.name):
                    target = destination / candidate.name
                    _verified_copy(candidate, target)
                    copies.append((candidate, target))

        with storage._presenter_database() as connection:
            if not previous:
                for presenter_id, face, voice in connection.execute(
                        "SELECT id, face_template, voice_template FROM presenters").fetchall():
                    for reference, directory in zip((face, voice), destinations):
                        if reference and not (directory / Path(reference).name).is_file():
                            raise OSError(f"A referenced biometric template is missing: {Path(reference).name}")
                    connection.execute(
                        "UPDATE presenters SET face_template = ?, voice_template = ? WHERE id = ?",
                        (str(destinations[0] / Path(face).name) if face else None,
                         str(destinations[1] / Path(voice).name) if voice else None, presenter_id),
                    )
                connection.execute("INSERT INTO migrations VALUES (?)", (marker,))
        # The store now points at the protected copies. A failed cleanup is retryable.
        for source, target in copies:
            _verified_copy(source, target)
            source.unlink()
        storage.FACE_DIR, storage.VOICE_DIR = destinations
