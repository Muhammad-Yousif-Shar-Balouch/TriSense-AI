import secrets
import threading
from dataclasses import dataclass
from typing import Any


@dataclass
class AuthenticationResult:
    face_status: str = "Pending"
    voice_status: str = "Pending"
    overall_status: str = "Access Denied"
    presenter_name: str | None = None
    user_id: str | None = None
    reason: str | None = None


DUPLICATE_ENROLLMENT_REJECTED = (
    "This person is already registered. "
    "Multiple registrations for the same face or voice are not allowed."
)
NOT_REGISTERED = "NOT REGISTERED"
VERIFICATION_FAILED = "VERIFICATION FAILED (retry)"


def format_authentication_attempt(
    face_match: dict[str, Any] | None,
    voice_match: dict[str, Any] | None,
) -> str:
    """Return one public-safe result string without exposing unknown-person data."""
    if face_match is None or voice_match is None:
        return NOT_REGISTERED
    if face_match.get("status") != "verified" or voice_match.get("status") != "verified":
        return VERIFICATION_FAILED
    if face_match.get("user_id") != voice_match.get("user_id"):
        return VERIFICATION_FAILED
    return f"VERIFIED ({face_match['name']})"


def format_duplicate_enrollment() -> str:
    return DUPLICATE_ENROLLMENT_REJECTED


def evaluate_liveness(
    face_motion_detected: bool,
    blink_detected: bool,
    challenge_spoken: bool,
    replay_score: float,
) -> bool:
    """Conservative challenge-response gate before biometric matching."""
    if replay_score < 0 or replay_score > 1:
        raise ValueError("Replay score must be between 0 and 1.")
    return bool(
        face_motion_detected
        and blink_detected
        and challenge_spoken
        and replay_score >= 0.85
    )


VOICE_CHALLENGE_WORDS = ("apple", "blue", "book", "chair", "cloud", "green", "light",
                    "moon", "paper", "river", "stone", "tree", "water", "window")
_challenge_lock = threading.Lock()
_last_phrase = ""


def new_voice_challenge(word_count: int = 4) -> str:
    """Issue distinct words and avoid an immediate repeat."""
    global _last_phrase
    with _challenge_lock:
        phrase = _last_phrase
        while phrase == _last_phrase:
            phrase = " ".join(secrets.SystemRandom().sample(VOICE_CHALLENGE_WORDS, word_count))
        _last_phrase = phrase
        return phrase


class FaceMovementChallenge:
    """Track a prompted sideways motion and return toward the initial position."""

    MOVEMENT_FRACTION = 0.22

    def __init__(self, direction: int) -> None:
        self.direction = direction
        self.reference = None
        self.moved = False

    def update(self, box: tuple[int, int, int, int]) -> bool:
        x, _, width, _ = box
        center = x + width / 2
        if self.reference is None:
            self.reference = center, width
            return False
        original, original_width = self.reference
        offset = (center - original) / original_width
        if not self.moved:
            self.moved = offset * self.direction >= self.MOVEMENT_FRACTION
            return False
        return abs(offset) <= 0.12


class AuthenticationPipeline:
    """Enforces face-first, voice-second authentication with fail-closed access."""

    def __init__(self, face_authenticator: Any, speaker_verifier: Any) -> None:
        self.face_authenticator = face_authenticator
        self.speaker_verifier = speaker_verifier

    def verify_face(self, frame: Any, user_id: str | None = None) -> dict[str, Any]:
        return self.face_authenticator.recognize(frame, user_id=user_id)

    def verify_voice(
        self,
        user_id: str,
        audio: Any,
        minimum_duration_seconds: float = 2.0,
        threshold: float | None = None,
        reference_embedding: Any | None = None,
    ) -> dict[str, Any]:
        verifier = (
            self.speaker_verifier()
            if callable(self.speaker_verifier)
            else self.speaker_verifier
        )
        options: dict[str, Any] = {
            "minimum_duration_seconds": minimum_duration_seconds,
        }
        if threshold is not None:
            options["threshold"] = threshold
        if reference_embedding is not None:
            options["reference_embedding"] = reference_embedding
        return verifier.verify(user_id, audio, **options)

    @staticmethod
    def grant_access(face_verified: bool, voice_verified: bool) -> bool:
        return bool(face_verified and voice_verified)

    def command_is_allowed(
        self, permission_manager: Any, domain: str, role: str, channel: str, action: str
    ) -> bool:
        return permission_manager.allows(domain, role, channel, action)


def is_authenticated_user(result: AuthenticationResult, user: dict[str, Any] | None) -> bool:
    return bool(
        user is not None
        and result.overall_status == "Authorized"
        and result.face_status == "Verified"
        and result.voice_status == "Verified"
        and result.user_id == user.get("id")
    )


def gesture_matches_authenticated_presenter(
    result: AuthenticationResult,
    user: dict[str, Any] | None,
    face_match: dict[str, Any],
    face_count: int,
    hand_count: int,
    face_box: tuple[int, int, int, int] | None,
    hand_center: tuple[float, float] | None,
    frame_size: tuple[int, int],
    require_identity: bool = True,
    require_hand_near_face: bool = True,
) -> bool:
    if (
        not is_authenticated_user(result, user)
        or face_count != 1
        or hand_count != 1
    ):
        return False
    if require_identity and (
        face_match.get("status") != "verified"
        or face_match.get("user_id") != result.user_id
    ):
        return False
    if not require_hand_near_face:
        return True
    if face_box is None or hand_center is None:
        return False

    frame_width, frame_height = frame_size
    x, y, width, height = face_box
    hand_x, hand_y = hand_center
    if (
        frame_width <= 0
        or frame_height <= 0
        or width <= 0
        or height <= 0
        or not 0 <= hand_x <= 1
        or not 0 <= hand_y <= 1
    ):
        return False

    face_center_x = x + width / 2
    hand_x_pixels = hand_x * frame_width
    hand_y_pixels = hand_y * frame_height
    return (
        abs(hand_x_pixels - face_center_x) <= max(width * 2, frame_width * 0.12)
        and y - height * 0.5 <= hand_y_pixels <= y + height * 5
    )
