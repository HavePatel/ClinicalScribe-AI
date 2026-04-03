"""Supabase persistence and retrieval service for ClinicalScribe."""

from __future__ import annotations

import json
import os
from uuid import UUID
from datetime import datetime, timezone
from typing import Any, Literal

import numpy as np
from dotenv import load_dotenv
from supabase import Client, create_client

from models.schemas import SoapNote, StreamResponse
from pipeline.audio_handler import ensure_wav_file
from utils.logger import get_logger


logger = get_logger("clinical_scribe.supabase")
DOCTOR_MATCH_THRESHOLD = float(os.getenv("DOCTOR_MATCH_THRESHOLD", "0.72"))
MIN_DOCTOR_SAMPLE_SECONDS = float(os.getenv("MIN_DOCTOR_SAMPLE_SECONDS", "2.5"))
VISIT_STATUS_AWAITING_REVIEW = os.getenv("VISIT_STATUS_AWAITING_REVIEW", "awaiting_review")
VISIT_STATUS_ERROR = os.getenv("VISIT_STATUS_ERROR", "error")


class SupabaseService:
    """Encapsulate EHR writes, transcript persistence, and doctor verification lookups."""

    def __init__(self) -> None:
        load_dotenv()
        self.url = os.getenv("SUPABASE_URL", "")
        self.key = os.getenv("SUPABASE_SERVICE_ROLE_KEY", "")
        self.client: Client | None = None

        if self.url and self.key:
            self.client = create_client(self.url, self.key)
        else:
            logger.warning("Supabase not configured; persistence calls will be no-ops.")

    async def score_doctor_voice_match(
        self,
        visit_id: str,
        audio_bytes: bytes,
        segment_start: float,
        segment_end: float,
        input_format: str = "webm",
    ) -> float | None:
        """Compare a speech segment against the assigned visit doctor's voiceprint."""

        if self.client is None:
            return None
        if not _is_uuid_like(visit_id):
            return None

        doctor_voiceprint = await self._fetch_visit_doctor_voiceprint(visit_id)
        if doctor_voiceprint is None:
            return None

        try:
            from resemblyzer import VoiceEncoder, preprocess_wav
            import soundfile as sf
        except Exception:
            logger.exception("Resemblyzer is unavailable.")
            return None

        wav_path = ensure_wav_file(audio_bytes, input_format=input_format)
        try:
            audio, sample_rate = sf.read(str(wav_path))
            start_index = max(int(segment_start * sample_rate), 0)
            end_index = max(int(segment_end * sample_rate), start_index + 1)
            segment_audio = audio[start_index:end_index]
            if len(segment_audio) == 0:
                return None
            segment_seconds = len(segment_audio) / float(sample_rate)
            if segment_seconds < MIN_DOCTOR_SAMPLE_SECONDS:
                logger.info(
                    "Skipping doctor voice match for short speech segment.",
                    extra={"visit_id": visit_id, "segment_seconds": round(segment_seconds, 3)},
                )
                return None

            encoder = VoiceEncoder()
            segment_embedding = encoder.embed_utterance(preprocess_wav(segment_audio, source_sr=sample_rate))
            score = _cosine_similarity(segment_embedding, doctor_voiceprint)
            logger.info(
                "Computed doctor voice match score.",
                extra={
                    "visit_id": visit_id,
                    "segment_start": round(segment_start, 3),
                    "segment_end": round(segment_end, 3),
                    "segment_seconds": round(segment_seconds, 3),
                    "doctor_match_score": round(score, 4),
                },
            )
            return score
        except Exception:
            logger.exception("Doctor voice verification failed", extra={"visit_id": visit_id})
            return None
        finally:
            wav_path.unlink(missing_ok=True)

    async def ensure_visit_exists(self, visit_id: str) -> bool:
        """Create a minimal visit row when a UUID visit has not been bootstrapped yet."""

        if self.client is None:
            return False
        if not _is_uuid_like(visit_id):
            logger.warning("Skipping visit bootstrap for non-UUID visit_id.", extra={"visit_id": visit_id})
            return False

        try:
            response = (
                self.client.table("visits")
                .select("id")
                .eq("id", visit_id)
                .limit(1)
                .execute()
            )
            rows = response.data or []
            if rows:
                return False

            self.client.table("visits").insert(
                {
                    "id": visit_id,
                    "transcript": "[]",
                }
            ).execute()
            logger.info("Bootstrapped visit row.", extra={"visit_id": visit_id})
            return True
        except Exception:
            logger.exception("Visit bootstrap failed", extra={"visit_id": visit_id})
            return False

    async def save_stream_responses(self, visit_id: str, payloads: list[StreamResponse]) -> None:
        """Persist finalized stream payloads to the transcript table."""

        if self.client is None or not payloads:
            return
        if not _is_uuid_like(visit_id):
            logger.warning("Skipping transcript persistence for non-UUID visit_id.", extra={"visit_id": visit_id})
            return

        rows = [
            {
                "visit_id": visit_id,
                "speaker": payload.speaker,
                "text": payload.text,
                "timestamp": payload.timestamp,
                "entities": [entity.model_dump() for entity in payload.entities],
                "is_final": payload.is_final,
            }
            for payload in payloads
        ]
        self.client.table("visit_transcripts").upsert(rows).execute()
        await self.append_transcript_history(visit_id, payloads)
        await self.log_audit_event(
            action="transcript_chunk_saved",
            visit_id=visit_id,
            payload={
                "chunk_count": len(payloads),
                "payloads": [payload.model_dump() for payload in payloads],
            },
        )

    async def upsert_visit_progress(self, visit_id: str, payload: StreamResponse) -> None:
        """Upsert visit-level progress every time a final segment lands."""

        if self.client is None:
            return
        if not _is_uuid_like(visit_id):
            logger.warning("Skipping visit upsert for non-UUID visit_id.", extra={"visit_id": visit_id})
            return
        try:
            self.client.table("visits").upsert(
                {
                    "id": visit_id,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
            ).execute()
        except Exception:
            logger.exception("Visit upsert failed", extra={"visit_id": visit_id})

    async def append_transcript_history(self, visit_id: str, payloads: list[StreamResponse]) -> None:
        """Append chunk payloads to the visit-level transcript JSON history string."""

        if self.client is None or not payloads:
            return
        if not _is_uuid_like(visit_id):
            logger.warning("Skipping transcript history update for non-UUID visit_id.", extra={"visit_id": visit_id})
            return

        try:
            response = (
                self.client.table("visits")
                .select("transcript")
                .eq("id", visit_id)
                .limit(1)
                .execute()
            )
            rows = response.data or []
            current_history = _parse_transcript_history(rows[0].get("transcript") if rows else None)
            current_history.extend(
                {
                    "visit_id": payload.visit_id,
                    "speaker": payload.speaker,
                    "text": payload.text,
                    "entities": [entity.model_dump() for entity in payload.entities],
                    "confidence": payload.confidence,
                    "is_final": payload.is_final,
                }
                for payload in payloads
            )
            self.client.table("visits").update(
                {
                    "transcript": json.dumps(current_history, ensure_ascii=True),
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
            ).eq("id", visit_id).execute()
        except Exception:
            logger.exception("Transcript history update failed", extra={"visit_id": visit_id})

    async def log_audit_event(
        self,
        action: str,
        visit_id: str | None = None,
        doctor_id: str | None = None,
        payload: dict[str, Any] | None = None,
    ) -> None:
        """Write a backend audit event without impacting the live stream on failure."""

        if self.client is None:
            return

        row: dict[str, Any] = {
            "action": action,
            "payload": payload or {},
        }
        if visit_id and _is_uuid_like(visit_id):
            row["visit_id"] = visit_id
        if doctor_id and _is_uuid_like(doctor_id):
            row["doctor_id"] = doctor_id

        try:
            self.client.table("audit_logs").insert(row).execute()
        except Exception:
            logger.exception("Audit log write failed", extra={"action": action, "visit_id": visit_id})

    async def fetch_full_transcript(self, visit_id: str) -> list[dict[str, Any]]:
        """Load transcript rows for finish-time SOAP generation."""

        if self.client is None:
            return []
        if not _is_uuid_like(visit_id):
            logger.warning("Cannot fetch transcript for non-UUID visit_id.", extra={"visit_id": visit_id})
            return []
        response = (
            self.client.table("visit_transcripts")
            .select("speaker,text,timestamp,entities")
            .eq("visit_id", visit_id)
            .order("timestamp")
            .execute()
        )
        return response.data or []

    async def fetch_visit_context(self, visit_id: str) -> dict[str, Any]:
        """Fetch contextual EHR data for RAG injection into Gemini."""

        if self.client is None:
            return {}
        if not _is_uuid_like(visit_id):
            logger.warning("Cannot fetch visit context for non-UUID visit_id.", extra={"visit_id": visit_id})
            return {}
        response = (
            self.client.table("visits")
            .select("id,allergies,history,medications,summary_context")
            .eq("id", visit_id)
            .limit(1)
            .execute()
        )
        rows = response.data or []
        return rows[0] if rows else {}

    async def fetch_visit_summary_payload(self, visit_id: str) -> dict[str, Any]:
        """Fetch the final visit summary artifact for websocket delivery."""

        if self.client is None:
            return {}
        if not _is_uuid_like(visit_id):
            logger.warning("Cannot fetch visit summary for non-UUID visit_id.", extra={"visit_id": visit_id})
            return {}
        response = (
            self.client.table("visits")
            .select("id,soap_json,billing_codes,status")
            .eq("id", visit_id)
            .limit(1)
            .execute()
        )
        rows = response.data or []
        return rows[0] if rows else {}

    async def fetch_patient(self, patient_id: str) -> dict[str, Any]:
        """Fetch patient metadata for the frontend header and risk cards."""

        if self.client is None:
            return {}
        if not _is_uuid_like(patient_id):
            logger.warning("Cannot fetch patient for non-UUID patient_id.", extra={"patient_id": patient_id})
            return {}

        response = (
            self.client.table("patients")
            .select("id,name,date_of_birth,allergies,history,created_at,primary_doctor_id")
            .eq("id", patient_id)
            .limit(1)
            .execute()
        )
        rows = response.data or []
        return rows[0] if rows else {}

    async def fetch_visit_details(self, visit_id: str) -> dict[str, Any]:
        """Fetch one visit with parsed transcript history for the frontend visit view."""

        if self.client is None:
            return {}
        if not _is_uuid_like(visit_id):
            logger.warning("Cannot fetch visit details for non-UUID visit_id.", extra={"visit_id": visit_id})
            return {}

        response = (
            self.client.table("visits")
            .select("id,patient_id,doctor_id,transcript,soap_json,billing_codes,status,created_at")
            .eq("id", visit_id)
            .limit(1)
            .execute()
        )
        rows = response.data or []
        if not rows:
            return {}

        visit = rows[0]
        transcript_history = _parse_transcript_history(visit.get("transcript"))
        doctor_name = await self._fetch_doctor_name(visit.get("doctor_id"))
        patient = await self.fetch_patient(visit.get("patient_id")) if visit.get("patient_id") else {}
        return {
            **visit,
            "transcript_history": transcript_history,
            "doctor_name": doctor_name,
            "patient": patient,
        }

    async def mark_visit_finalizing(self, visit_id: str) -> None:
        """Record the finish-time transition before SOAP generation begins."""

        if self.client is None:
            return
        if not _is_uuid_like(visit_id):
            logger.warning("Skipping finalizing update for non-UUID visit_id.", extra={"visit_id": visit_id})
            return
        self.client.table("visits").update(
            {
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        ).eq("id", visit_id).execute()

    async def persist_soap_note(
        self,
        visit_id: str,
        soap_note: SoapNote,
        billing_codes: list[dict[str, str]] | None = None,
    ) -> None:
        """Persist the validated SOAP and billing artifact to the visit row."""

        if self.client is None:
            return
        if not _is_uuid_like(visit_id):
            logger.warning("Skipping SOAP persistence for non-UUID visit_id.", extra={"visit_id": visit_id})
            return
        self.client.table("visits").update(
            {
                "status": VISIT_STATUS_AWAITING_REVIEW,
                "soap_json": soap_note.model_dump(),
                "billing_codes": billing_codes or [],
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        ).eq("id", visit_id).execute()

    async def mark_visit_error(self, visit_id: str, message: str) -> None:
        """Mark visit finalization as failed without affecting transcript streaming."""

        if self.client is None:
            return
        if not _is_uuid_like(visit_id):
            logger.warning("Skipping error status update for non-UUID visit_id.", extra={"visit_id": visit_id})
            return
        try:
            self.client.table("visits").update(
                {
                    "status": VISIT_STATUS_ERROR,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
            ).eq("id", visit_id).execute()
            await self.log_audit_event(
                action="visit_error",
                visit_id=visit_id,
                payload={"message": message},
            )
        except Exception:
            logger.exception("Visit error status update failed", extra={"visit_id": visit_id})

    async def _fetch_visit_doctor_voiceprint(self, visit_id: str) -> np.ndarray | None:
        """Fetch the voiceprint of the doctor assigned to the current visit."""

        if self.client is None:
            return None
        try:
            visit_response = (
                self.client.table("visits")
                .select("doctor_id")
                .eq("id", visit_id)
                .limit(1)
                .execute()
            )
            visit_rows = visit_response.data or []
            if not visit_rows:
                return None

            doctor_id = visit_rows[0].get("doctor_id")
            if not doctor_id or not _is_uuid_like(str(doctor_id)):
                return None

            doctor_response = (
                self.client.table("doctors")
                .select("voiceprint")
                .eq("id", doctor_id)
                .limit(1)
                .execute()
            )
            doctor_rows = doctor_response.data or []
            if not doctor_rows:
                return None
            return _parse_voiceprint(doctor_rows[0].get("voiceprint"))
        except Exception:
            logger.exception("Failed to fetch visit doctor voiceprint", extra={"visit_id": visit_id})
            return None

    async def _fetch_doctor_name(self, doctor_id: str | None) -> str | None:
        """Fetch the doctor's display name for visit detail and PDF export."""

        if self.client is None or not doctor_id or not _is_uuid_like(doctor_id):
            return None
        try:
            response = (
                self.client.table("doctors")
                .select("name")
                .eq("id", doctor_id)
                .limit(1)
                .execute()
            )
            rows = response.data or []
            return rows[0].get("name") if rows else None
        except Exception:
            logger.exception("Failed to fetch doctor name", extra={"doctor_id": doctor_id})
            return None


def _parse_voiceprint(raw_voiceprint: Any) -> np.ndarray | None:
    """Parse pgvector-like voiceprint storage formats into a NumPy array."""

    if raw_voiceprint is None:
        return None
    if isinstance(raw_voiceprint, list):
        return np.asarray(raw_voiceprint, dtype=np.float32)
    if isinstance(raw_voiceprint, str):
        try:
            import json

            return np.asarray(json.loads(raw_voiceprint), dtype=np.float32)
        except Exception:
            return None
    return None


def _cosine_similarity(left: np.ndarray, right: np.ndarray) -> float:
    """Compute cosine similarity for speaker embeddings."""

    left_norm = np.linalg.norm(left)
    right_norm = np.linalg.norm(right)
    if left_norm == 0 or right_norm == 0:
        return -1.0
    return float(np.dot(left, right) / (left_norm * right_norm))


def _parse_transcript_history(raw_value: Any) -> list[dict[str, Any]]:
    """Parse the visits.transcript JSON-string history into a mutable list."""

    if raw_value in (None, ""):
        return []
    if isinstance(raw_value, list):
        return [item for item in raw_value if isinstance(item, dict)]
    if isinstance(raw_value, str):
        try:
            loaded = json.loads(raw_value)
            if isinstance(loaded, list):
                return [item for item in loaded if isinstance(item, dict)]
        except Exception:
            return []
    return []


def _is_uuid_like(value: str) -> bool:
    """Return True when the supplied identifier parses as a UUID."""

    try:
        UUID(str(value))
        return True
    except Exception:
        return False
