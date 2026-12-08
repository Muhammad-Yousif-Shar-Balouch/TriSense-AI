import json
import importlib.util
import queue
import re
import threading
import tempfile
import time
import unicodedata
import urllib.request
import zipfile
from pathlib import Path
from typing import Any, Iterator

import numpy as np
import sounddevice as sd

from modules.storage import MODEL_DIR
from modules.voice_identification import TARGET_SAMPLE_RATE, trim_recording_silence


VOSK_MODEL_URL = "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip"
MAX_COMMAND_AUDIO_SECONDS = 12

_COMMAND_WORDS = {
    "start": "start",
    "shuru": "start",
    "next": "next",
    "agla": "next",
    "aage": "next",
    "previous": "previous",
    "pichla": "previous",
    "peeche": "previous",
    "stop": "pause",
    "pause": "pause",
    "ruko": "pause",
    "अगला": "next",
    "पिछला": "previous",
    "शुरू": "start",
    "रुको": "pause",
    "اگلا": "next",
    "پچھلا": "previous",
    "شروع": "start",
    "رکو": "pause",
}


def _normalise_words(text: str) -> list[str]:
    # Keep unknown tokens so they cannot make a longer phrase look exact.
    cleaned = re.sub(r"\[[^\]]*\]", " unknown ", text.lower())
    return "".join(
        character if unicodedata.category(character)[0] in {"L", "M", "N"} else " "
        for character in cleaned
    ).split()


def resolve_command(text: str, wake_word: str = "slide", *, push_to_talk: bool = False) -> str | None:
    """Match an exact phrase, with one-word shortcuts for push-to-talk."""
    words = _normalise_words(text)
    if push_to_talk and len(words) == 1:
        return _COMMAND_WORDS.get(words[0])
    wake_words = _normalise_words(wake_word)
    if len(wake_words) != 1:
        return None
    if words == [wake_words[0], "start", "presentation"] or (
        words == ["start", "presentation"] and push_to_talk
    ):
        return "start"
    if len(words) != 2:
        return None
    accepted_wakes = {wake_words[0]}
    if wake_words[0] == "slide":
        accepted_wakes.update({"स्लाइड", "سلائیڈ"})
    return _COMMAND_WORDS.get(words[1]) if words[0] in accepted_wakes else None


def _result_confidence(result: dict[str, Any]) -> float | None:
    words = result.get("result")
    if not isinstance(words, list) or not words:
        return None
    confidences = [
        word.get("conf")
        for word in words
        if isinstance(word, dict) and isinstance(word.get("conf"), (int, float))
    ]
    if len(confidences) != len(words):
        return None
    return min(float(confidence) for confidence in confidences)


class VoiceCommandRecognizer:
    """Local Vosk command recognition; speaker verification is a separate step."""

    def __init__(self, model_path: Path | None = None) -> None:
        self.model_path = model_path or MODEL_DIR / "vosk-model-small-en-us-0.15"
        self._model: Any = None

    @property
    def available(self) -> bool:
        return importlib.util.find_spec("vosk") is not None

    def prepare(self) -> None:
        self._load_model()

    def _ensure_model(self) -> None:
        if self.model_path.is_dir():
            return
        if self.model_path.name != "vosk-model-small-en-us-0.15":
            raise RuntimeError(f"The configured Vosk model folder is missing: {self.model_path}")
        self.model_path.parent.mkdir(parents=True, exist_ok=True)
        archive_path: Path | None = None
        try:
            with tempfile.NamedTemporaryFile(
                dir=self.model_path.parent, suffix=".zip", delete=False
            ) as archive_file:
                archive_path = Path(archive_file.name)
                request = urllib.request.Request(
                    VOSK_MODEL_URL, headers={"User-Agent": "TriSenseAI/1.0"}
                )
                total_bytes = 0
                with urllib.request.urlopen(request, timeout=60) as response:
                    while True:
                        chunk = response.read(1024 * 1024)
                        if not chunk:
                            break
                        total_bytes += len(chunk)
                        if total_bytes > 100 * 1024 * 1024:
                            raise RuntimeError("The Vosk model archive exceeds the expected size.")
                        archive_file.write(chunk)
            if archive_path.stat().st_size < 1_000_000:
                raise RuntimeError("The downloaded Vosk model archive is incomplete.")

            with tempfile.TemporaryDirectory(
                dir=self.model_path.parent, prefix=".vosk-extract-"
            ) as extraction_dir:
                extraction_root = Path(extraction_dir).resolve()
                with zipfile.ZipFile(archive_path) as archive:
                    for member in archive.infolist():
                        destination = (extraction_root / member.filename).resolve()
                        if destination != extraction_root and extraction_root not in destination.parents:
                            raise RuntimeError("The Vosk model archive contains an unsafe path.")
                    archive.extractall(extraction_root)
                extracted_model = extraction_root / self.model_path.name
                if not extracted_model.is_dir():
                    raise RuntimeError("The archive does not contain the expected Vosk model folder.")
                extracted_model.replace(self.model_path)
        except Exception as error:
            raise RuntimeError(
                "Could not install the local Vosk command model. "
                "Check internet access or follow the manual model instructions in README.md."
            ) from error
        finally:
            if archive_path is not None:
                archive_path.unlink(missing_ok=True)

    def _load_model(self) -> Any:
        if not self.available:
            raise RuntimeError("Install the 'vosk' package to use voice commands.")
        self._ensure_model()
        if self._model is None:
            try:
                from vosk import Model
            except ImportError as error:
                raise RuntimeError("Install the 'vosk' package to use voice commands.") from error
            self._model = Model(str(self.model_path))
        return self._model

    @staticmethod
    def _new_recognizer(model: Any, vosk: Any) -> Any:
        # Free transcription preserves surrounding speech for the exact-phrase check.
        recognizer = vosk.KaldiRecognizer(model, TARGET_SAMPLE_RATE)
        recognizer.SetWords(True)
        return recognizer

    @staticmethod
    def _resample_chunk(audio: np.ndarray, source_rate: int) -> np.ndarray:
        source = np.asarray(audio, dtype=np.float32).reshape(-1)
        if source_rate == TARGET_SAMPLE_RATE:
            return source
        target_count = round(source.size * TARGET_SAMPLE_RATE / source_rate)
        if target_count <= 0:
            return np.empty(0, dtype=np.float32)
        source_positions = np.arange(source.size, dtype=np.float64)
        target_positions = (
            np.arange(target_count, dtype=np.float64) * source_rate / TARGET_SAMPLE_RATE
        )
        return np.interp(target_positions, source_positions, source).astype(np.float32)

    def transcribe(
        self, audio: np.ndarray, *, vocabulary: tuple[str, ...] | None = None,
    ) -> dict[str, Any]:
        """Transcribe microphone audio for either a challenge or a command."""
        import vosk

        recognizer = self._new_recognizer(self._load_model(), vosk)
        if vocabulary:
            recognizer.SetGrammar(json.dumps([*vocabulary, "[unk]"]))
        recording = trim_recording_silence(audio)
        pcm = np.clip(recording * 32767, -32768, 32767).astype("<i2").tobytes()
        segments = []
        # Drain each endpoint so pauses between words do not discard earlier speech.
        chunk_bytes = TARGET_SAMPLE_RATE // 4 * 2
        for start in range(0, len(pcm), chunk_bytes):
            if recognizer.AcceptWaveform(pcm[start:start + chunk_bytes]):
                segments.append(json.loads(recognizer.Result()))
        segments.append(json.loads(recognizer.FinalResult()))
        return {
            "text": " ".join(segment["text"] for segment in segments if segment.get("text")),
            "result": [word for segment in segments for word in segment.get("result", [])],
        }

    def recognize(
        self,
        audio: np.ndarray,
        wake_word: str = "slide",
        confidence_threshold: float = 0.65,
    ) -> dict[str, Any]:
        if not 0 <= confidence_threshold <= 1:
            raise ValueError("Voice confidence threshold must be between 0 and 1.")
        result = self.transcribe(audio)
        text = result.get("text", "").strip()
        confidence = _result_confidence(result)
        action = resolve_command(text, wake_word)
        if confidence is None or confidence < confidence_threshold:
            action = None
        return {
            "text": text or "No supported command recognized",
            "action": action,
            "confidence": confidence,
        }

    def listen(
        self,
        stop_event: threading.Event,
        wake_word: str = "slide",
        confidence_threshold: float = 0.65,
        listening_event: threading.Event | None = None,
        *,
        push_to_talk: bool = False,
        device: int | None = None,
        command_resolver=None,
        evaluation_bind=None,
    ) -> Iterator[dict[str, Any]]:
        """Listen to microphone phrases, optionally gated by a push-to-talk event."""
        if push_to_talk and listening_event is None:
            raise ValueError("Single-word commands require a push-to-talk gate.")
        if not 0 <= confidence_threshold <= 1:
            raise ValueError("Voice confidence threshold must be between 0 and 1.")
        model = self._load_model()
        try:
            import vosk
        except ImportError as error:
            raise RuntimeError("Install the 'vosk' package to use voice commands.") from error

        sample_rate = int(sd.query_devices(device=device, kind="input")["default_samplerate"])
        block_size = max(1, round(sample_rate * 0.1))
        audio_queue: queue.Queue[np.ndarray] = queue.Queue(maxsize=32)
        lost_audio = threading.Event()

        def receive_audio(
            input_data: np.ndarray,
            _frames: int,
            _time_info: Any,
            status: Any,
        ) -> None:
            if status or input_data.ndim != 2 or input_data.shape[1] != 1:
                lost_audio.set()
                return
            chunk = input_data[:, 0].copy()
            try:
                audio_queue.put_nowait(chunk)
            except queue.Full:
                lost_audio.set()

        last_listening_state: bool | None = None
        while not stop_event.is_set():
            listening_enabled = (
                listening_event is None or listening_event.is_set()
            )
            if not listening_enabled:
                if last_listening_state is not False:
                    yield {"kind": "listening_paused"}
                    last_listening_state = False
                stop_event.wait(0.1)
                continue
            while True:
                try:
                    audio_queue.get_nowait()
                except queue.Empty:
                    break
            recognizer = self._new_recognizer(model, vosk)
            utterance_chunks: list[np.ndarray] = []
            utterance_samples = 0
            max_samples = TARGET_SAMPLE_RATE * MAX_COMMAND_AUDIO_SECONDS
            speech_started = False
            pending_command: dict[str, Any] | None = None
            last_meter_update = 0.0
            lost_audio.clear()

            stream_started = time.perf_counter_ns()
            observation = evaluation_bind() if evaluation_bind is not None else None
            speech_detected_at = None
            with sd.InputStream(
                device=device,
                samplerate=sample_rate,
                blocksize=block_size,
                channels=1,
                dtype="float32",
                callback=receive_audio,
            ) as stream:
                last_audio = time.monotonic()
                if last_listening_state is not True:
                    yield {"kind": "listening_started",
                           "observation": observation,
                           "device_open_ms": (time.perf_counter_ns() - stream_started) / 1e6}
                    last_listening_state = True
                while (
                    not stop_event.is_set()
                    and (listening_event is None or listening_event.is_set())
                ):
                    if lost_audio.is_set():
                        raise RuntimeError("Microphone audio was interrupted. Check the device and retry.")
                    try:
                        chunk = audio_queue.get(timeout=0.2)
                    except queue.Empty:
                        if not stream.active or time.monotonic() - last_audio > 3:
                            raise RuntimeError("No microphone audio. Check the device connection and Windows permissions.")
                        continue
                    last_audio = time.monotonic()
                    chunk = self._resample_chunk(chunk, sample_rate)
                    if chunk.size == 0:
                        continue
                    if not np.isfinite(chunk).all():
                        raise RuntimeError("The microphone returned invalid audio. Check the device and retry.")
                    level = float(np.sqrt(np.mean(chunk ** 2)))
                    now = time.monotonic()
                    if now - last_meter_update >= 0.15:
                        yield {"kind": "microphone_level", "level": min(100, round(level * 2500))}
                        last_meter_update = now
                    if not speech_started and level >= 0.004:
                        speech_started = True
                        speech_detected_at = time.perf_counter_ns()
                        yield {"kind": "speech_started"}
                    # Always keep the raw audio. Previously a quiet microphone
                    # never crossed the level gate, so only 0.5 s of pre-roll was
                    # handed to speaker verification and every command failed.
                    utterance_chunks.append(chunk)
                    utterance_samples += chunk.size
                    while utterance_samples > max_samples and utterance_chunks:
                        removed = utterance_chunks.pop(0)
                        utterance_samples -= removed.size
                    pcm = np.clip(chunk * 32767, -32768, 32767).astype("<i2").tobytes()
                    if not recognizer.AcceptWaveform(pcm):
                        continue
                    result = json.loads(recognizer.Result())
                    if result.get("text"):
                        break
                    utterance_chunks.clear()
                    utterance_samples = 0
                    speech_started = False
                    speech_detected_at = None
                    recognizer.Reset()
                else:
                    result = json.loads(recognizer.FinalResult())

                if lost_audio.is_set():
                    raise RuntimeError("Microphone audio was interrupted. Check the device and retry.")
                text = result.get("text", "").strip()
                if text and utterance_chunks and not stop_event.is_set():
                    confidence = _result_confidence(result)
                    action = (command_resolver(text) if command_resolver else
                              resolve_command(text, wake_word, push_to_talk=push_to_talk))
                    if confidence is None or confidence < confidence_threshold:
                        action = None
                    pending_command = {
                        "kind": "command", "text": text, "action": action,
                        "observation": observation,
                        "confidence": confidence,
                        "audio": trim_recording_silence(np.concatenate(utterance_chunks)),
                    }
                    if speech_detected_at is not None:
                        pending_command["recognition_ms"] = (time.perf_counter_ns() - speech_detected_at) / 1e6

            if pending_command is not None:
                while True:
                    try:
                        audio_queue.get_nowait()
                    except queue.Empty:
                        break
                yield pending_command
