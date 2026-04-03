import asyncio
import io
import os
import tempfile
import time
from contextlib import suppress
from dataclasses import dataclass, field
from pathlib import Path

from pydub import AudioSegment

from utils.logger import get_logger


logger = get_logger("clinical_scribe.audio")

AUDIO_SEGMENT_SECONDS = int(os.getenv("AUDIO_SEGMENT_SECONDS", "5"))
SILENCE_WARNING_SECONDS = int(os.getenv("SILENCE_WARNING_SECONDS", "10"))
MEMORY_SPILL_THRESHOLD_BYTES = int(
    os.getenv("MEMORY_SPILL_THRESHOLD_BYTES", str(25 * 1024 * 1024))
)
TMP_AUDIO_DIR = Path(os.getenv("TMP_AUDIO_DIR", tempfile.gettempdir()))
APPROX_BYTES_PER_SECOND = int(os.getenv("APPROX_AUDIO_BYTES_PER_SECOND", "32000"))
INPUT_AUDIO_FORMAT = os.getenv("INPUT_AUDIO_FORMAT", "webm")
RECOVERY_DIR = Path(os.getenv("RECOVERY_DIR", "recovery"))
SILENCE_RMS_THRESHOLD = int(os.getenv("SILENCE_RMS_THRESHOLD", "100"))
SEGMENT_CONTEXT_SECONDS = float(os.getenv("SEGMENT_CONTEXT_SECONDS", "2.0"))


@dataclass
class AudioBuffer:
    memory: io.BytesIO = field(default_factory=io.BytesIO)
    temp_file_path: Path | None = None
    lock: asyncio.Lock = field(default_factory=asyncio.Lock)

    async def append(self, chunk: bytes) -> None:
        async with self.lock:
            if self.temp_file_path is None and self.memory.tell() + len(chunk) > MEMORY_SPILL_THRESHOLD_BYTES:
                self._spill_to_disk()

            if self.temp_file_path is not None:
                with self.temp_file_path.open("ab") as temp_file:
                    temp_file.write(chunk)
            else:
                self.memory.write(chunk)

    async def snapshot(self) -> bytes:
        async with self.lock:
            if self.temp_file_path is not None:
                return self.temp_file_path.read_bytes()
            return self.memory.getvalue()

    async def size(self) -> int:
        async with self.lock:
            if self.temp_file_path is not None and self.temp_file_path.exists():
                return self.temp_file_path.stat().st_size
            return len(self.memory.getvalue())

    async def ready_for_processing(self) -> bool:
        size = await self.size()
        approx_seconds = max(size / APPROX_BYTES_PER_SECOND, 0)
        return approx_seconds >= AUDIO_SEGMENT_SECONDS

    async def reset(self) -> None:
        async with self.lock:
            self.memory = io.BytesIO()
            if self.temp_file_path is not None:
                with suppress(FileNotFoundError):
                    self.temp_file_path.unlink()
            self.temp_file_path = None

    def _spill_to_disk(self) -> None:
        TMP_AUDIO_DIR.mkdir(parents=True, exist_ok=True)
        with tempfile.NamedTemporaryFile(
            suffix=".wav",
            dir=TMP_AUDIO_DIR,
            delete=False,
        ) as temp_file:
            temp_file.write(self.memory.getvalue())
            self.temp_file_path = Path(temp_file.name)
        self.memory = io.BytesIO()
        logger.warning("Audio buffer spilled to disk", extra={"temp_file_path": str(self.temp_file_path)})


def persist_audio_bytes(
    audio_bytes: bytes,
    suffix: str = ".webm",
    directory: Path | None = None,
) -> Path:
    target_dir = directory or TMP_AUDIO_DIR
    target_dir.mkdir(parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(delete=False, suffix=suffix, dir=target_dir) as temp_file:
        temp_file.write(audio_bytes)
        return Path(temp_file.name)


def ensure_wav_file(audio_bytes: bytes, input_format: str = INPUT_AUDIO_FORMAT) -> Path:
    normalized_format = input_format.lower()
    if normalized_format == "wav":
        wav_path = persist_audio_bytes(audio_bytes, suffix=".wav")
        audio = AudioSegment.from_file(wav_path, format="wav")
        audio = audio.set_frame_rate(16000).set_channels(1)
        audio.export(wav_path, format="wav")
        return wav_path

    source_path = persist_audio_bytes(audio_bytes, suffix=f".{normalized_format}")
    wav_path = persist_audio_bytes(b"", suffix=".wav")
    try:
        audio = AudioSegment.from_file(source_path, format=normalized_format)
        audio = audio.set_frame_rate(16000).set_channels(1)
        audio.export(wav_path, format="wav")
        return wav_path
    finally:
        with suppress(FileNotFoundError):
            source_path.unlink()


def audio_is_silent(audio_bytes: bytes, input_format: str = INPUT_AUDIO_FORMAT) -> bool:
    try:
        audio = AudioSegment.from_file(io.BytesIO(audio_bytes), format=input_format)
        return audio.rms <= SILENCE_RMS_THRESHOLD
    except Exception:
        logger.exception("Failed to determine if audio is silent.")
        return False


def build_contextual_segment(
    previous_segment: bytes | None,
    current_segment: bytes,
    input_format: str = INPUT_AUDIO_FORMAT,
    context_seconds: float = SEGMENT_CONTEXT_SECONDS,
) -> tuple[bytes, float]:
    """Prepend a short tail from the previous segment to preserve sentence continuity."""

    if not previous_segment or context_seconds <= 0:
        return current_segment, 0.0

    previous_audio = AudioSegment.from_file(io.BytesIO(previous_segment), format=input_format)
    current_audio = AudioSegment.from_file(io.BytesIO(current_segment), format=input_format)
    context_ms = min(int(context_seconds * 1000), len(previous_audio))
    if context_ms <= 0:
        return current_segment, 0.0

    combined = previous_audio[-context_ms:] + current_audio
    buffer = io.BytesIO()
    combined.export(buffer, format=input_format)
    return buffer.getvalue(), context_ms / 1000.0


def save_recovery_audio(
    audio_bytes: bytes,
    visit_id: str,
    reason: str,
    input_format: str = INPUT_AUDIO_FORMAT,
) -> Path:
    RECOVERY_DIR.mkdir(parents=True, exist_ok=True)
    safe_reason = "".join(ch if ch.isalnum() or ch in ("-", "_") else "_" for ch in reason)[:32]
    timestamp = int(time.time())
    recovery_path = RECOVERY_DIR / f"{visit_id}_{safe_reason}_{timestamp}.{input_format}"
    recovery_path.write_bytes(audio_bytes)
    logger.warning("Saved recovery audio", extra={"visit_id": visit_id, "path": str(recovery_path)})
    return recovery_path


@dataclass
class VisitSession:
    visit_id: str
    audio_buffer: AudioBuffer = field(default_factory=AudioBuffer)
    pending_segments: asyncio.Queue[bytes] = field(default_factory=asyncio.Queue)
    previous_segment_bytes: bytes | None = None
    visit_bootstrapped: bool = False
    last_client_seen: float = field(default_factory=time.monotonic)
    last_non_silent_at: float = field(default_factory=time.monotonic)
    silence_warning_sent: bool = False
    processing_task: asyncio.Task | None = None
    input_format: str = INPUT_AUDIO_FORMAT
    stream_mode: str = "buffered"

    def touch(self) -> None:
        self.last_client_seen = time.monotonic()

    def mark_audio_activity(self, silent: bool) -> bool:
        now = time.monotonic()
        if not silent:
            self.last_non_silent_at = now
            self.silence_warning_sent = False
            return False

        if self.silence_warning_sent:
            return False

        if now - self.last_non_silent_at >= SILENCE_WARNING_SECONDS:
            self.silence_warning_sent = True
            return True

        return False

    async def enqueue_segment(self, chunk: bytes) -> None:
        await self.pending_segments.put(chunk)

    async def next_segment(self) -> bytes | None:
        if self.pending_segments.empty():
            return None
        return await self.pending_segments.get()

    def has_pending_segments(self) -> bool:
        return not self.pending_segments.empty()
