import asyncio
import os

from dotenv import load_dotenv
from pydantic import BaseModel, Field
import soundfile as sf
import torch

from pipeline.audio_handler import ensure_wav_file
from utils.logger import get_logger


logger = get_logger("clinical_scribe.diarizer")


class SpeakerSegment(BaseModel):
    start: float = Field(ge=0)
    end: float = Field(ge=0)
    speaker: str = Field(min_length=1)


class PyannoteDiarizer:
    def __init__(self) -> None:
        load_dotenv()
        self.model_name = os.getenv("PYANNOTE_MODEL", "pyannote/speaker-diarization-3.1")
        self.device = os.getenv("PYANNOTE_DEVICE", "cpu")
        self.token = os.getenv("HUGGINGFACE_TOKEN", "")
        self._pipeline = None

    def _get_pipeline(self):
        if self._pipeline is None:
            from pyannote.audio import Pipeline

            self._pipeline = Pipeline.from_pretrained(self.model_name, token=self.token)
            self._pipeline.to(torch.device(self.device))
        return self._pipeline

    async def diarize(self, audio_bytes: bytes, input_format: str = "webm") -> list[SpeakerSegment]:
        wav_path = ensure_wav_file(audio_bytes, input_format=input_format)
        try:
            diarization = await asyncio.to_thread(self._run_pipeline, wav_path)
            return diarization
        finally:
            wav_path.unlink(missing_ok=True)

    def _run_pipeline(self, wav_path):
        pipeline = self._get_pipeline()
        waveform, sample_rate = sf.read(str(wav_path), dtype="float32")
        if waveform.ndim == 1:
            waveform_tensor = torch.from_numpy(waveform).unsqueeze(0)
        else:
            waveform_tensor = torch.from_numpy(waveform).transpose(0, 1)

        diarization_output = pipeline(
            {
                "waveform": waveform_tensor,
                "sample_rate": int(sample_rate),
            }
        )

        diarization = getattr(
            diarization_output,
            "exclusive_speaker_diarization",
            getattr(diarization_output, "speaker_diarization", diarization_output),
        )
        segments: list[SpeakerSegment] = []
        for turn, _, speaker in diarization.itertracks(yield_label=True):
            segments.append(
                SpeakerSegment(
                    start=float(turn.start),
                    end=float(turn.end),
                    speaker=str(speaker),
                )
            )
        return segments
