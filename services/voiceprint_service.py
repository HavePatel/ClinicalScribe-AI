"""Voice enrollment service backed by pyannote speaker embeddings."""

from __future__ import annotations

import os
from typing import Any

from dotenv import load_dotenv
from huggingface_hub.errors import GatedRepoError
import numpy as np
import soundfile as sf
import torch

from pipeline.audio_handler import ensure_wav_file
from utils.logger import get_logger


logger = get_logger("clinical_scribe.voiceprint")


class VoiceprintServiceError(RuntimeError):
    """Base error for voiceprint enrollment and matching failures."""


class VoiceprintConfigurationError(VoiceprintServiceError):
    """Raised when the voiceprint model is not configured correctly."""


class VoiceprintValidationError(VoiceprintServiceError):
    """Raised when enrollment audio does not meet minimum quality requirements."""


class VoiceprintService:
    """Generate doctor voiceprints for enrollment-time identity binding."""

    def __init__(self) -> None:
        load_dotenv()
        self.model_name = os.getenv("PYANNOTE_EMBEDDING_MODEL", "").strip()
        self.legacy_model_name = os.getenv("PYANNOTE_MODEL", "").strip()
        self.device_name = os.getenv("PYANNOTE_DEVICE", "cpu")
        self.huggingface_token = os.getenv("HUGGINGFACE_TOKEN", "")
        self.embedding_dimensions = int(os.getenv("VOICEPRINT_DIMENSIONS", "128"))
        self.minimum_enrollment_seconds = float(os.getenv("MIN_ENROLLMENT_SECONDS", "20"))
        self._inference: Any = None

    def _resolve_model_name(self) -> str:
        if self.model_name:
            return self.model_name
        if self.legacy_model_name:
            raise VoiceprintConfigurationError(
                "Voiceprint enrollment is configured with PYANNOTE_MODEL only. "
                "Set PYANNOTE_EMBEDDING_MODEL to a speaker-embedding model and restart the API."
            )
        raise VoiceprintConfigurationError(
            "Voiceprint enrollment is not configured. "
            "Set PYANNOTE_EMBEDDING_MODEL and restart the API."
        )

    def _get_inference(self) -> Any:
        if self._inference is None:
            import torch
            from pyannote.audio import Inference, Model

            model_name = self._resolve_model_name()
            try:
                model = Model.from_pretrained(
                    model_name,
                    token=self.huggingface_token or None,
                )
            except GatedRepoError as error:
                raise VoiceprintConfigurationError(
                    "Voiceprint model access was denied by Hugging Face. "
                    "Accept the model terms for the configured repository and provide a valid HUGGINGFACE_TOKEN."
                ) from error
            except Exception as error:
                raise VoiceprintServiceError(
                    f"Voiceprint model '{model_name}' could not be loaded: {error}"
                ) from error
            model.to(torch.device(self.device_name))
            self._inference = Inference(model, window="whole")
        return self._inference

    async def generate_embedding(self, audio_bytes: bytes, input_format: str = "webm") -> list[float]:
        """Convert an enrollment clip into a serialized embedding vector."""

        wav_path = ensure_wav_file(audio_bytes, input_format=input_format)
        try:
            waveform, sample_rate = sf.read(str(wav_path))
            duration_seconds = len(waveform) / float(sample_rate) if sample_rate else 0.0
            if duration_seconds < self.minimum_enrollment_seconds:
                raise VoiceprintValidationError(
                    f"Enrollment audio must be at least {int(self.minimum_enrollment_seconds)} seconds."
                )
            waveform = torch.tensor(waveform).float()
            if waveform.ndim == 1:
                waveform = waveform.unsqueeze(0)
            else:
                waveform = waveform.T
            embedding = self._get_inference()(
                {
                    "waveform": waveform,
                    "sample_rate": sample_rate,
                }
            )
            if hasattr(embedding, "tolist"):
                return _serialize_embedding(embedding.tolist(), self.embedding_dimensions)
            raise RuntimeError("Pyannote embedding output is not serializable.")
        except VoiceprintValidationError:
            raise
        except VoiceprintServiceError:
            logger.exception("Voice enrollment embedding generation failed.")
            raise
        except Exception as error:
            logger.exception("Voice enrollment embedding generation failed.")
            raise VoiceprintServiceError("Voice enrollment embedding generation failed.") from error
        finally:
            wav_path.unlink(missing_ok=True)

    async def generate_embedding_from_wav(self, wav_path: str) -> list[float]:
        """Embed a WAV file path using the same enrollment model for live comparison."""

        try:
            waveform, sample_rate = sf.read(wav_path)
            waveform = torch.tensor(waveform).float()
            if waveform.ndim == 1:
                waveform = waveform.unsqueeze(0)
            else:
                waveform = waveform.T
            embedding = self._get_inference()(
                {
                    "waveform": waveform,
                    "sample_rate": sample_rate,
                }
            )
            if hasattr(embedding, "tolist"):
                return _serialize_embedding(embedding.tolist(), self.embedding_dimensions)
            raise RuntimeError("Pyannote embedding output is not serializable.")
        except VoiceprintServiceError:
            raise
        except Exception as error:
            raise VoiceprintServiceError("Voice verification embedding generation failed.") from error


def _serialize_embedding(raw_embedding: Any, embedding_dimensions: int) -> list[float]:
    embedding_array = np.asarray(raw_embedding, dtype=np.float32).reshape(-1)
    if embedding_array.size == 0:
        raise RuntimeError("Pyannote embedding output was empty.")

    if embedding_array.size >= embedding_dimensions:
        embedding_array = embedding_array[:embedding_dimensions]
    else:
        embedding_array = np.pad(
            embedding_array,
            (0, embedding_dimensions - embedding_array.size),
            mode="constant",
        )
    return _normalize_embedding(embedding_array).tolist()


def _normalize_embedding(embedding: np.ndarray) -> np.ndarray:
    norm = float(np.linalg.norm(embedding))
    if norm <= 0:
        raise RuntimeError("Pyannote embedding norm was zero.")
    return embedding / norm
