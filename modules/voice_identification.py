import logging
from threading import Lock
from typing import Any

import numpy as np
import sounddevice as sd
from modules.storage import (
    BIOMETRIC_ENROLLMENT_LOCK,
    DuplicateEnrollmentError,
    MODEL_DIR,
    user_voice_path,
)
from modules import storage


SPEAKER_MODEL = "speechbrain/spkrec-ecapa-voxceleb"
TARGET_SAMPLE_RATE = 16000
VOICE_TEMPLATE_VERSION = 3
MIN_COMMAND_SPEECH_SECONDS = 0.25
_RECORDING_LOCK = Lock()


def has_current_voice_template(user: dict[str, Any]) -> bool:
    version = user.get("voice_template_version", 0)
    return isinstance(version, int) and version >= VOICE_TEMPLATE_VERSION


FRAME_LENGTH = 400
FRAME_HOP = 160
VOICED_AUTOCORRELATION_THRESHOLD = 0.45
MIN_VOICED_FRAME_RATIO = 0.12
NARROWBAND_ENERGY_RATIO = 0.98


def has_voiced_content(audio: np.ndarray) -> bool:
    """Screen for voicing and reject recordings dominated by a single steady tone."""
    if audio.size < FRAME_LENGTH or not np.isfinite(audio).all():
        return False
    centered = audio - audio.mean()
    spectrum = np.abs(np.fft.rfft(centered * np.hanning(audio.size))) ** 2
    peak = int(np.argmax(spectrum))
    tone_energy = spectrum[max(0, peak - 2):peak + 3].sum()
    if tone_energy >= NARROWBAND_ENERGY_RATIO * spectrum.sum():
        return False
    voiced_frames = 0
    valid_frames = 0
    for start in range(0, audio.size - FRAME_LENGTH + 1, FRAME_HOP):
        frame = audio[start : start + FRAME_LENGTH].astype(np.float64, copy=True)
        frame -= frame.mean()
        norm = float(np.linalg.norm(frame))
        if norm < 1e-8:
            continue
        frame /= norm
        autocorrelation = np.correlate(frame, frame, mode="full")[FRAME_LENGTH - 1 :]
        periodicity = float(np.max(autocorrelation[40:230]))
        valid_frames += 1
        voiced_frames += periodicity >= VOICED_AUTOCORRELATION_THRESHOLD
    return valid_frames > 0 and voiced_frames / valid_frames >= MIN_VOICED_FRAME_RATIO


def trim_recording_silence(audio: np.ndarray, sample_rate: int = TARGET_SAMPLE_RATE) -> np.ndarray:
    """Trim long leading/trailing silence while preserving a short speech margin."""
    samples = np.asarray(audio, dtype=np.float32).reshape(-1)
    if samples.size == 0:
        return samples
    frame_size = max(1, round(sample_rate * 0.02))
    frame_count = (samples.size + frame_size - 1) // frame_size
    padded = np.pad(samples, (0, frame_count * frame_size - samples.size))
    rms = np.sqrt(np.mean(padded.reshape(frame_count, frame_size) ** 2, axis=1))
    peak = float(rms.max())
    if peak < 0.002:
        return samples
    active_frames = np.flatnonzero(rms >= max(0.0015, peak * 0.08))
    if active_frames.size == 0:
        return samples
    margin = round(0.2 * sample_rate)
    start = max(0, int(active_frames[0]) * frame_size - margin)
    end = min(samples.size, (int(active_frames[-1]) + 1) * frame_size + margin)
    return samples[start:end]


class MicrophoneInitializationError(RuntimeError):
    pass


class MicrophoneCaptureError(RuntimeError):
    pass


def record_audio(seconds: float, sample_rate: int = TARGET_SAMPLE_RATE, *,
                 device: int | None = None, progress=None) -> np.ndarray:
    if seconds <= 0:
        raise ValueError("Recording duration must be positive.")
    if sample_rate <= 0:
        raise ValueError("Microphone sample rate must be positive.")
    if sample_rate != TARGET_SAMPLE_RATE:
        raise ValueError(f"Speaker and command models require {TARGET_SAMPLE_RATE} Hz audio.")
    # sounddevice's convenience recording and wait share one global stream.
    with _RECORDING_LOCK:
        try:
            device_rate = int(sd.query_devices(device=device, kind="input")["default_samplerate"])
            if progress is not None:
                stream = sd.InputStream(samplerate=device_rate, channels=1, dtype="float32", device=device)
            else:
                recording = sd.rec(
                    int(seconds * device_rate),
                    samplerate=device_rate,
                    channels=1,
                    dtype="float32",
                    device=device,
                )
        except (ValueError, sd.PortAudioError) as error:
            raise MicrophoneInitializationError("Could not open the selected microphone.") from error
        try:
            if progress is None:
                status = sd.wait(ignore_errors=False)
            else:
                total = round(seconds * device_rate)
                recording = np.empty(total, dtype=np.float32)
                captured = 0
                status = False
                with stream:
                    logging.getLogger("web_app").info("Microphone open device=%s rate=%d channels=1",
                                                    stream.device, device_rate)
                    progress(0, seconds)
                    while captured < total:
                        size = min(max(1, device_rate // 10), total - captured)
                        block, overflow = stream.read(size)
                        if overflow:
                            status = True
                            break
                        samples = block[:, 0]
                        if not np.isfinite(samples).all():
                            status = True
                            break
                        recording[captured:captured + size] = samples
                        captured += size
                        level = float(np.sqrt(np.mean(samples ** 2)))
                        progress(level, (total - captured) / device_rate)
                    if not status:
                        logging.getLogger("web_app").info(
                            "Microphone recording duration_ms=%d rms=%.5f",
                            captured * 1000 / device_rate, np.sqrt(np.mean(recording ** 2)))
        except sd.PortAudioError as error:
            raise MicrophoneCaptureError("Microphone capture was interrupted.") from error
    audio = recording.reshape(-1)
    if status or audio.size == 0 or not np.isfinite(audio).all():
        raise MicrophoneCaptureError("Microphone capture returned interrupted or invalid audio. Try again.")
    if device_rate == sample_rate:
        return audio
    source_positions = np.arange(audio.size, dtype=np.float64) / device_rate
    target_size = round(audio.size * sample_rate / device_rate)
    target_positions = np.arange(target_size, dtype=np.float64) / sample_rate
    return np.interp(target_positions, source_positions, audio).astype(np.float32)


VOICE_ENROLLMENT_MIN_SECONDS = 2.0


class VoiceEnrollmentQualityError(ValueError):
    pass


class SpeakerVerifier:
    """CPU-capable ECAPA-TDNN speaker embeddings; audio is not persisted."""

    def __init__(self, threshold: float = 0.65) -> None:
        if not -1 <= threshold <= 1:
            raise ValueError("The voice-similarity threshold must be between -1 and 1.")
        self.threshold = threshold
        self._classifier: Any = None

    def _load_model(self) -> Any:
        if self._classifier is None:
            MODEL_DIR.mkdir(parents=True, exist_ok=True)
            try:
                from speechbrain.utils.fetching import LocalStrategy
                from speechbrain.inference.speaker import EncoderClassifier

                self._classifier = EncoderClassifier.from_hparams(
                    source=SPEAKER_MODEL,
                    savedir=str(MODEL_DIR / "speechbrain-ecapa"),
                    run_opts={"device": "cpu"},
                    local_strategy=LocalStrategy.COPY,
                )
            except ImportError as error:
                raise RuntimeError(
                    "Install the requirements to use speaker verification (SpeechBrain and PyTorch)."
                ) from error
            except Exception as error:
                raise RuntimeError(
                    "Could not load the ECAPA speaker-verification model. "
                    "Check the internet connection for the first model download."
                ) from error
        return self._classifier

    def prepare(self) -> None:
        self._load_model()

    def embed(
        self,
        audio: np.ndarray,
        sample_rate: int = TARGET_SAMPLE_RATE,
        minimum_duration_seconds: float = 2.0,
        pad_short_audio: bool = False,
    ) -> np.ndarray:
        if sample_rate != TARGET_SAMPLE_RATE:
            raise ValueError(f"Audio must be resampled to {TARGET_SAMPLE_RATE} Hz.")
        if minimum_duration_seconds <= 0:
            raise ValueError("Minimum speech duration must be positive.")
        audio = trim_recording_silence(audio, sample_rate)
        if not has_voiced_content(audio):
            raise ValueError("No voiced speech detected. Speak clearly and retry.")
        minimum_samples = round(sample_rate * minimum_duration_seconds)
        if audio.size < minimum_samples:
            # Short commands such as "next" are valid speaker samples. Instead of
            # rejecting them (or padding them with pure silence, which weakens the
            # ECAPA embedding), repeat the spoken word with tiny gaps until the
            # model has enough real speech frames to compare. Enrollment does not pad.
            if pad_short_audio and audio.size >= sample_rate * 0.2:
                gap = np.zeros(max(1, round(sample_rate * 0.05)), dtype=np.float32)
                segment = np.concatenate((audio.astype(np.float32, copy=False), gap))
                repeats = int(np.ceil(minimum_samples / segment.size))
                audio = np.tile(segment, repeats)[:minimum_samples]
            else:
                raise ValueError(
                    f"Speak clearly for at least {minimum_duration_seconds:g} seconds."
                )
        if not np.isfinite(audio).all() or float(np.max(np.abs(audio))) < 0.002:
            raise ValueError("The recording is silent or invalid; check the microphone.")
        import torch

        waveform = torch.from_numpy(audio.copy()).unsqueeze(0)
        with torch.inference_mode():
            embedding = self._load_model().encode_batch(waveform)
        vector = embedding.squeeze().cpu().numpy().astype(np.float32)
        norm = float(np.linalg.norm(vector))
        if norm == 0:
            raise RuntimeError("The speaker model returned an invalid embedding.")
        return vector / norm

    def enroll(
        self, user_id: str, recordings: list[np.ndarray], *, minimum_duration_seconds: float = VOICE_ENROLLMENT_MIN_SECONDS,
        previous_template: str | None = None,
    ) -> None:
        if len(recordings) < 3:
            raise ValueError("Capture at least 3 separate voice samples.")
        # Enrollment uses three real recordings without padding or repetition.
        embeddings = []
        for index, audio in enumerate(recordings, start=1):
            try:
                embeddings.append(self.embed(audio, minimum_duration_seconds=minimum_duration_seconds))
            except ValueError as error:
                raise VoiceEnrollmentQualityError(f"Voice sample {index}: {error}") from error
        embeddings = np.stack(embeddings)
        profile = embeddings.mean(axis=0)
        norm = float(np.linalg.norm(profile))
        if not np.isfinite(norm) or norm == 0:
            raise ValueError("Could not build a voice profile from these recordings.")
        profile /= norm
        with BIOMETRIC_ENROLLMENT_LOCK:
            duplicate_id = self._find_duplicate_profile(
                profile,
                exclude_user_id=user_id,
                sample_embeddings=embeddings,
                previous_template=previous_template,
            )
            if duplicate_id is not None:
                raise DuplicateEnrollmentError()
            agreements = embeddings @ embeddings.T
            pairs = agreements[np.triu_indices(len(embeddings), k=1)]
            if not np.isfinite(pairs).all() or float(pairs.min()) < self.threshold:
                raise VoiceEnrollmentQualityError(
                    "The recordings did not sound consistent. Use the same microphone, "
                    "speak at the same distance, and record all three samples again."
                )
            path = user_voice_path(user_id)
            temporary = path.with_suffix(".tmp.npy")
            np.save(temporary, profile)
            temporary.replace(path)

    def verify(
        self,
        user_id: str,
        audio: np.ndarray,
        sample_rate: int = TARGET_SAMPLE_RATE,
        minimum_duration_seconds: float = 2.0,
        threshold: float | None = None,
        reference_embedding: np.ndarray | None = None,
    ) -> dict[str, Any]:
        if threshold is not None and not -1 <= threshold <= 1:
            raise ValueError("The voice-similarity threshold must be between -1 and 1.")
        path = user_voice_path(user_id)
        try:
            profile = np.load(path, allow_pickle=False).astype(np.float32)
        except (OSError, ValueError, EOFError) as error:
            raise storage.BiometricTemplateError("The enrolled voice profile could not be loaded.") from error
        candidate = self.embed(
            audio,
            sample_rate,
            minimum_duration_seconds=minimum_duration_seconds,
            pad_short_audio=True,
        )
        if profile.shape != candidate.shape:
            raise storage.BiometricTemplateError("The stored speaker profile is incompatible with this model.")
        denominator = float(np.linalg.norm(profile) * np.linalg.norm(candidate))
        if not np.isfinite(denominator) or denominator == 0:
            raise storage.BiometricTemplateError("The stored speaker profile is invalid.")
        similarity = float(np.dot(profile, candidate) / denominator)
        # The authentication recording is captured in the same session and on the
        # same microphone as the commands. Comparing against it as well makes very
        # short command words far more reliable without another model inference.
        if reference_embedding is not None:
            reference = np.asarray(reference_embedding, dtype=np.float32).reshape(-1)
            if reference.shape == candidate.shape:
                reference_norm = float(np.linalg.norm(reference))
                if reference_norm > 0:
                    similarity = max(
                        similarity,
                        float(np.dot(reference, candidate) / reference_norm),
                    )
        required = self.threshold if threshold is None else float(threshold)
        return {
            "status": "verified" if similarity >= required else "failed",
            "similarity": similarity,
            "threshold": required,
            "embedding": candidate,
        }

    def find_duplicate(
        self,
        recordings: list[np.ndarray],
        sample_rate: int = TARGET_SAMPLE_RATE,
        exclude_user_id: str | None = None,
    ) -> str | None:
        """Return the ID of an existing voice match, or None."""
        if len(recordings) < 1:
            return None
        candidate_profiles = [
            self.embed(audio, sample_rate)
            for audio in recordings
        ]
        profile = candidate_profiles[0]
        if len(candidate_profiles) > 1:
            profile = np.stack(candidate_profiles).mean(axis=0)
            profile /= np.linalg.norm(profile)

        with BIOMETRIC_ENROLLMENT_LOCK:
            return self._find_duplicate_profile(profile, exclude_user_id)

    def _find_duplicate_profile(
        self,
        profile: np.ndarray,
        exclude_user_id: str | None = None,
        *,
        sample_embeddings: np.ndarray | None = None,
        previous_template: str | None = None,
    ) -> str | None:
        storage.validate_biometric_references("voice", (exclude_user_id, previous_template))
        for path in storage.VOICE_DIR.glob("*.npy"):
            if path.name.endswith(".tmp.npy"):
                continue
            user_id = path.stem
            if user_id in (exclude_user_id, previous_template):
                continue
            try:
                existing = np.load(path, allow_pickle=False).astype(np.float32)
            except (OSError, ValueError, EOFError) as error:
                raise storage.BiometricTemplateError(
                    f"Cannot check for duplicate voices because stored template {path.name} "
                    "could not be read. Have the workstation administrator repair it before retrying."
                ) from error
            denominator = float(np.linalg.norm(existing))
            if existing.shape != profile.shape or not np.isfinite(denominator) or denominator == 0:
                raise storage.BiometricTemplateError("An existing voice template is invalid or incompatible.")
            existing_unit = existing / denominator
            similarity = float(np.dot(existing_unit, profile))
            if similarity >= self.threshold:
                return user_id
            if sample_embeddings is not None:
                matching_samples = np.count_nonzero(sample_embeddings @ existing_unit >= self.threshold)
                if matching_samples > len(sample_embeddings) // 2:
                    return user_id
        return None
