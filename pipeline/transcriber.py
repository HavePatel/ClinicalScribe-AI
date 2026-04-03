import io
import os

from dotenv import load_dotenv
from groq import AsyncGroq
from pydantic import BaseModel, Field
from tenacity import RetryError
from tenacity import (
    retry,
    retry_if_exception,
    retry_if_exception_type,
    stop_after_attempt,
    wait_exponential,
)

from utils.logger import get_logger


logger = get_logger("clinical_scribe.transcriber")

AUDIO_SEGMENT_SECONDS = int(os.getenv("AUDIO_SEGMENT_SECONDS", "5"))


class TranscriptSegment(BaseModel):
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    text: str = Field(min_length=1)


class TranscriptionError(Exception):
    pass


def _is_rate_limit_error(error: Exception) -> bool:
    status_code = getattr(error, "status_code", None)
    if status_code == 429:
        return True

    response = getattr(error, "response", None)
    if response is not None and getattr(response, "status_code", None) == 429:
        return True

    return "429" in str(error)


class GroqTranscriber:
    def __init__(self, client: AsyncGroq | None = None) -> None:
        load_dotenv()
        self.api_key = os.getenv("GROQ_API_KEY", "")
        self.model = os.getenv("GROQ_MODEL", "whisper-large-v3-turbo")
        self.client = client or (AsyncGroq(api_key=self.api_key) if self.api_key else None)

    @retry(
        reraise=True,
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=16),
        retry=retry_if_exception(_is_rate_limit_error),
    )
    async def _transcribe_with_retry(
        self,
        audio_bytes: bytes,
        input_format: str = "webm",
    ) -> list[TranscriptSegment]:
        if self.client is None:
            raise TranscriptionError("Groq client is not configured.")

        audio_file = io.BytesIO(audio_bytes)
        audio_file.name = f"segment.{input_format}"

        response = await self.client.audio.transcriptions.create(
            file=audio_file,
            model=self.model,
            response_format="verbose_json",
            temperature=0,
        )

        segments = getattr(response, "segments", None) or []
        parsed_segments: list[TranscriptSegment] = []
        for item in segments:
            parsed_segments.append(
                TranscriptSegment(
                    start=float(item["start"] if isinstance(item, dict) else item.start),
                    end=float(item["end"] if isinstance(item, dict) else item.end),
                    text=(item["text"] if isinstance(item, dict) else item.text).strip(),
                )
            )

        if parsed_segments:
            return parsed_segments

        text = getattr(response, "text", "").strip()
        if not text:
            return []

        return [
            TranscriptSegment(
                start=0.0,
                end=float(AUDIO_SEGMENT_SECONDS),
                text=text,
            )
        ]

    async def transcribe(
        self,
        audio_bytes: bytes,
        input_format: str = "webm",
    ) -> list[TranscriptSegment]:
        try:
            return await self._transcribe_with_retry(audio_bytes, input_format=input_format)
        except RetryError as error:
            raise TranscriptionError("Groq transcription failed after 3 retries.") from error
        except Exception as error:
            if _is_rate_limit_error(error):
                raise TranscriptionError("Groq transcription failed after 3 retries.") from error
            raise TranscriptionError(str(error)) from error
