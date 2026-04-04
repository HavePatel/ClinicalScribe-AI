"""Supabase persistence and retrieval service for ClinicalScribe."""

from __future__ import annotations

import io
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
from services.voiceprint_service import VoiceprintService
from utils.logger import get_logger


logger = get_logger("clinical_scribe.supabase")
DOCTOR_MATCH_THRESHOLD = float(os.getenv("DOCTOR_MATCH_THRESHOLD", "0.65"))
MIN_DOCTOR_SAMPLE_SECONDS = float(os.getenv("MIN_DOCTOR_SAMPLE_SECONDS", "2.5"))
VISIT_STATUS_ACTIVE = os.getenv("VISIT_STATUS_ACTIVE", "active")
VISIT_STATUS_AWAITING_REVIEW = os.getenv("VISIT_STATUS_AWAITING_REVIEW", "awaiting_review")
VISIT_STATUS_APPROVED = os.getenv("VISIT_STATUS_APPROVED", "approved")
VISIT_STATUS_COMPLETED = os.getenv("VISIT_STATUS_COMPLETED", "completed")
VISIT_STATUS_ERROR = os.getenv("VISIT_STATUS_ERROR", "error")
VISIT_TERMINAL_STATUSES = [status for status in [VISIT_STATUS_COMPLETED, VISIT_STATUS_APPROVED] if status]
PATIENT_SELECT_WITH_OPTIONAL_COLUMNS = (
    "id,name,date_of_birth,age,blood_type,gender,phone,allergies,history,immunizations,created_at,primary_doctor_id"
)
PATIENT_SELECT_BASE_COLUMNS = "id,name,date_of_birth,allergies,history,created_at,primary_doctor_id"
DOCTOR_SELECT_WITH_OPTIONAL_COLUMNS = "id,name,email,hospital_name,medical_specialty,voiceprint,updated_at"
DOCTOR_SELECT_BASE_COLUMNS = "id,name,email,voiceprint,updated_at"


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
        self.voiceprint_service = VoiceprintService()

    async def verify_doctor_token(self, token: str) -> dict[str, Any]:
        """Validate a Supabase access token and return the authenticated doctor context."""

        if self.client is None:
            raise RuntimeError("Supabase is not configured.")
        if not token:
            raise ValueError("Missing bearer token.")

        response = self.client.auth.get_user(token)
        user = getattr(response, "user", None)
        if user is None:
            raise ValueError("Invalid Supabase token.")

        doctor_id = _auth_attr(user, "id")
        if not doctor_id or not _is_uuid_like(doctor_id):
            raise ValueError("Authenticated user is missing a valid doctor id.")

        return {
            "id": doctor_id,
            "email": _auth_attr(user, "email"),
            "user_metadata": _auth_attr(user, "user_metadata") or {},
        }

    async def ensure_doctor_record(
        self,
        doctor_id: str,
        email: str | None = None,
        name: str | None = None,
    ) -> None:
        """Create or update the doctor row so downstream visit ownership is stable."""

        if self.client is None or not _is_uuid_like(doctor_id):
            return

        row: dict[str, Any] = {"id": doctor_id, "updated_at": datetime.now(timezone.utc).isoformat()}
        if email:
            row["email"] = email
        if name:
            row["name"] = name

        try:
            self.client.table("doctors").upsert(row).execute()
        except Exception as error:
            if _is_missing_column_error(error, "doctors"):
                fallback_row: dict[str, Any] = {
                    "id": doctor_id,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
                if name:
                    fallback_row["name"] = name
                self.client.table("doctors").upsert(fallback_row).execute()
                return
            logger.exception("Doctor upsert failed", extra={"doctor_id": doctor_id})

    async def save_doctor_voiceprint(self, doctor_id: str, voiceprint: list[float]) -> None:
        """Persist the enrolled doctor embedding to the doctors table."""

        if self.client is None or not _is_uuid_like(doctor_id):
            return

        self.client.table("doctors").update(
            {
                "voiceprint": voiceprint,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        ).eq("id", doctor_id).execute()

    async def fetch_doctor_profile(self, doctor_id: str) -> dict[str, Any]:
        """Return the doctor's persisted profile for dashboard display."""

        if self.client is None or not _is_uuid_like(doctor_id):
            return {}

        query = self.client.table("doctors").select(DOCTOR_SELECT_WITH_OPTIONAL_COLUMNS).eq("id", doctor_id).limit(1)
        response = await self._execute_with_missing_column_fallback(
            query,
            table_name="doctors",
            fallback_factory=lambda: self.client.table("doctors")
            .select(DOCTOR_SELECT_BASE_COLUMNS)
            .eq("id", doctor_id)
            .limit(1),
        )
        rows = response.data or []
        return rows[0] if rows else {}

    async def update_doctor_profile(
        self,
        doctor_id: str,
        *,
        name: str | None = None,
        email: str | None = None,
        hospital_name: str | None = None,
        medical_specialty: str | None = None,
    ) -> dict[str, Any]:
        """Persist mutable doctor profile fields used by settings/profile pages."""

        if self.client is None or not _is_uuid_like(doctor_id):
            return {}

        payload: dict[str, Any] = {"updated_at": datetime.now(timezone.utc).isoformat()}
        if name is not None:
            payload["name"] = name
        if email is not None:
            payload["email"] = email
        if hospital_name is not None:
            payload["hospital_name"] = hospital_name
        if medical_specialty is not None:
            payload["medical_specialty"] = medical_specialty

        try:
            self.client.table("doctors").upsert({"id": doctor_id, **payload}).execute()
        except Exception as error:
            if not _is_missing_column_error(error, "doctors"):
                raise
            fallback_payload = dict(payload)
            fallback_payload.pop("hospital_name", None)
            fallback_payload.pop("medical_specialty", None)
            self.client.table("doctors").upsert({"id": doctor_id, **fallback_payload}).execute()
        return await self.fetch_doctor_profile(doctor_id)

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

        wav_path = ensure_wav_file(audio_bytes, input_format=input_format)
        try:
            import soundfile as sf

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

            segment_wav_bytes = _encode_wav_bytes(segment_audio, sample_rate)
            segment_wav_path = ensure_wav_file(segment_wav_bytes, input_format="wav")
            try:
                segment_embedding = np.asarray(
                    await self.voiceprint_service.generate_embedding_from_wav(str(segment_wav_path)),
                    dtype=np.float32,
                )
            finally:
                segment_wav_path.unlink(missing_ok=True)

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

    async def ensure_visit_exists(
        self,
        visit_id: str,
        doctor_id: str | None = None,
        patient_id: str | None = None,
    ) -> bool:
        """Create a minimal visit row and bind it to the authenticated doctor when needed."""

        if self.client is None:
            return False
        if not _is_uuid_like(visit_id):
            logger.warning("Skipping visit bootstrap for non-UUID visit_id.", extra={"visit_id": visit_id})
            return False
        if doctor_id and not _is_uuid_like(doctor_id):
            logger.warning("Skipping visit bootstrap for invalid doctor_id.", extra={"doctor_id": doctor_id})
            return False
        if patient_id and not _is_uuid_like(patient_id):
            patient_id = None

        try:
            response = (
                self.client.table("visits")
                .select("id,doctor_id,patient_id")
                .eq("id", visit_id)
                .limit(1)
                .execute()
            )
            rows = response.data or []
            if rows:
                existing = rows[0]
                existing_doctor_id = existing.get("doctor_id")
                updates: dict[str, Any] = {}

                if doctor_id and existing_doctor_id and existing_doctor_id != doctor_id:
                    raise PermissionError("Visit belongs to a different doctor.")
                if doctor_id and not existing_doctor_id:
                    updates["doctor_id"] = doctor_id
                if patient_id and not existing.get("patient_id"):
                    updates["patient_id"] = patient_id
                if updates:
                    updates["updated_at"] = datetime.now(timezone.utc).isoformat()
                    self.client.table("visits").update(updates).eq("id", visit_id).execute()
                return False

            self.client.table("visits").insert(
                {
                    "id": visit_id,
                    "doctor_id": doctor_id,
                    "patient_id": patient_id,
                    "status": VISIT_STATUS_ACTIVE,
                    "transcript": [],
                }
            ).execute()
            logger.info("Bootstrapped visit row.", extra={"visit_id": visit_id})
            return True
        except PermissionError:
            raise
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

    async def replace_stream_responses(self, visit_id: str, payloads: list[StreamResponse]) -> None:
        """Replace persisted transcript rows with a final full-session transcription."""

        if self.client is None:
            return
        if not _is_uuid_like(visit_id):
            logger.warning("Skipping transcript replacement for non-UUID visit_id.", extra={"visit_id": visit_id})
            return

        transcript_payload = [
            {
                "visit_id": payload.visit_id,
                "speaker": payload.speaker,
                "text": payload.text,
                "entities": [entity.model_dump() for entity in payload.entities],
                "confidence": payload.confidence,
                "is_final": payload.is_final,
            }
            for payload in payloads
        ]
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

        self.client.table("visit_transcripts").delete().eq("visit_id", visit_id).execute()
        if rows:
            self.client.table("visit_transcripts").insert(rows).execute()
        self.client.table("visits").update(
            {
                "transcript": transcript_payload,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        ).eq("id", visit_id).execute()
        await self.log_audit_event(
            action="transcript_replaced",
            visit_id=visit_id,
            payload={"chunk_count": len(payloads)},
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
        """Append chunk payloads to the visit-level transcript JSON history."""

        if self.client is None or not payloads:
            return
        if not _is_uuid_like(visit_id):
            logger.warning("Skipping transcript history update for non-UUID visit_id.", extra={"visit_id": visit_id})
            return

        transcript_payload = [
            {
                "visit_id": payload.visit_id,
                "speaker": payload.speaker,
                "text": payload.text,
                "entities": [entity.model_dump() for entity in payload.entities],
                "confidence": payload.confidence,
                "is_final": payload.is_final,
            }
            for payload in payloads
        ]

        try:
            self.client.rpc(
                "append_visit_transcript",
                {
                    "p_visit_id": visit_id,
                    "p_payload": transcript_payload,
                },
            ).execute()
            return
        except Exception:
            logger.warning(
                "JSONB append RPC unavailable; falling back to read-modify-write.",
                extra={"visit_id": visit_id},
            )

        try:
            response = self.client.table("visits").select("transcript").eq("id", visit_id).limit(1).execute()
            rows = response.data or []
            current_history = _parse_transcript_history(rows[0].get("transcript") if rows else None)
            current_history.extend(transcript_payload)
            self.client.table("visits").update(
                {
                    "transcript": current_history,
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

    async def fetch_patient(self, patient_id: str, doctor_id: str | None = None) -> dict[str, Any]:
        """Fetch patient metadata for the frontend header and risk cards."""

        if self.client is None:
            return {}
        if not _is_uuid_like(patient_id):
            logger.warning("Cannot fetch patient for non-UUID patient_id.", extra={"patient_id": patient_id})
            return {}

        query = self.client.table("patients").select(PATIENT_SELECT_WITH_OPTIONAL_COLUMNS).eq("id", patient_id)
        if doctor_id and _is_uuid_like(doctor_id):
            query = query.eq("primary_doctor_id", doctor_id)
        query = query.limit(1)
        response = await self._execute_with_missing_column_fallback(
            query,
            table_name="patients",
            fallback_factory=lambda: _build_patient_fallback_query(
                self.client,
                patient_id=patient_id,
                doctor_id=doctor_id,
            ),
        )
        rows = response.data or []
        return rows[0] if rows else {}

    async def fetch_patient_export_record(self, patient_id: str, doctor_id: str | None = None) -> dict[str, Any]:
        """Fetch a schema-safe patient record for PDF export without optional column assumptions."""

        if self.client is None:
            return {}
        if not _is_uuid_like(patient_id):
            logger.warning("Cannot fetch export patient for non-UUID patient_id.", extra={"patient_id": patient_id})
            return {}

        query = _build_patient_fallback_query(self.client, patient_id=patient_id, doctor_id=doctor_id)
        response = query.execute()
        rows = response.data or []
        return rows[0] if rows else {}

    async def list_patients_for_doctor(self, doctor_id: str) -> list[dict[str, Any]]:
        """Return the current doctor's patients ordered by recency."""

        if self.client is None or not _is_uuid_like(doctor_id):
            return []

        query = (
            self.client.table("patients")
            .select(PATIENT_SELECT_WITH_OPTIONAL_COLUMNS)
            .eq("primary_doctor_id", doctor_id)
            .order("created_at", desc=True)
        )
        response = await self._execute_with_missing_column_fallback(
            query,
            table_name="patients",
            fallback_factory=lambda: self.client.table("patients")
            .select(PATIENT_SELECT_BASE_COLUMNS)
            .eq("primary_doctor_id", doctor_id)
            .order("created_at", desc=True),
        )
        return response.data or []

    async def create_patient_for_doctor(
        self,
        doctor_id: str,
        *,
        name: str,
        age: int | None = None,
        gender: str | None = None,
        blood_type: str | None = None,
        phone: str | None = None,
        date_of_birth: str | None = None,
        allergies: list[str] | None = None,
        history: str | None = None,
    ) -> dict[str, Any]:
        """Create a patient row owned by the authenticated doctor."""

        if self.client is None or not _is_uuid_like(doctor_id):
            return {}

        payload: dict[str, Any] = {
            "name": name,
            "primary_doctor_id": doctor_id,
            "allergies": allergies or [],
            "history": history or "",
        }
        if age is not None:
            payload["age"] = age
        if gender:
            payload["gender"] = gender
        if blood_type:
            payload["blood_type"] = blood_type
        if phone:
            payload["phone"] = phone
        if date_of_birth:
            payload["date_of_birth"] = date_of_birth

        try:
            response = self.client.table("patients").insert(payload).execute()
        except Exception as error:
            if not _is_missing_column_error(error, "patients"):
                raise
            fallback_payload = dict(payload)
            fallback_payload.pop("age", None)
            fallback_payload.pop("gender", None)
            fallback_payload.pop("blood_type", None)
            fallback_payload.pop("phone", None)
            response = self.client.table("patients").insert(fallback_payload).execute()
        rows = response.data or []
        return rows[0] if rows else {}

    async def list_visits_for_patient(self, patient_id: str, doctor_id: str) -> list[dict[str, Any]]:
        """Return visits for a patient scoped to the authenticated doctor."""

        if self.client is None or not _is_uuid_like(patient_id) or not _is_uuid_like(doctor_id):
            return []

        response = (
            self.client.table("visits")
            .select("id,patient_id,doctor_id,soap_json,billing_codes,status,created_at")
            .eq("patient_id", patient_id)
            .eq("doctor_id", doctor_id)
            .order("created_at", desc=True)
            .execute()
        )
        return response.data or []

    async def list_active_visits_for_doctor(self, doctor_id: str) -> list[dict[str, Any]]:
        """Return non-completed visits enriched with patient details for the dashboard queue."""

        if self.client is None or not _is_uuid_like(doctor_id):
            return []

        try:
            response = (
                self.client.table("visits")
                .select("id,patient_id,doctor_id,soap_json,billing_codes,status,created_at")
                .eq("doctor_id", doctor_id)
                .eq("status", VISIT_STATUS_ACTIVE)
                .order("created_at", desc=False)
                .execute()
            )
        except Exception:
            logger.exception("Active queue query failed", extra={"doctor_id": doctor_id})
            return []

        visits = response.data or []
        if not visits:
            return []

        patient_map = {
            patient.get("id"): patient
            for patient in await self.list_patients_for_doctor(doctor_id)
            if patient.get("id")
        }
        enriched_visits: list[dict[str, Any]] = []
        for visit in visits:
            patient_id = visit.get("patient_id")
            if not patient_id:
                continue
            enriched_visits.append(
                {
                    **visit,
                    "patient": patient_map.get(patient_id) or {},
                }
            )
        return enriched_visits

    async def search_patients_for_doctor(self, doctor_id: str, query: str) -> list[dict[str, Any]]:
        """Search the patient's roster by fuzzy name or identifier prefix."""

        if self.client is None or not _is_uuid_like(doctor_id):
            return []

        normalized_query = query.strip()
        if not normalized_query:
            return await self.list_patients_for_doctor(doctor_id)

        patients = await self.list_patients_for_doctor(doctor_id)
        lowered_query = normalized_query.lower()
        return [
            patient
            for patient in patients
            if lowered_query in str(patient.get("name") or "").lower()
            or lowered_query in str(patient.get("id") or "").lower()
        ]

    async def _execute_with_missing_column_fallback(
        self,
        query: Any,
        *,
        table_name: str,
        fallback_factory: Any,
    ) -> Any:
        """Execute a Supabase query and retry with a reduced projection if optional columns are absent."""

        try:
            return query.execute()
        except Exception as error:
            if not _is_missing_column_error(error, table_name):
                raise
            return fallback_factory().execute()

    async def fetch_visit_details(self, visit_id: str, doctor_id: str | None = None) -> dict[str, Any]:
        """Fetch one visit with parsed transcript history for the frontend visit view."""

        if self.client is None:
            return {}
        if not _is_uuid_like(visit_id):
            logger.warning("Cannot fetch visit details for non-UUID visit_id.", extra={"visit_id": visit_id})
            return {}

        query = self.client.table("visits").select(
            "id,patient_id,doctor_id,transcript,soap_json,billing_codes,status,created_at"
        ).eq("id", visit_id)
        if doctor_id and _is_uuid_like(doctor_id):
            query = query.eq("doctor_id", doctor_id)
        response = query.limit(1).execute()
        rows = response.data or []
        if not rows:
            return {}

        visit = rows[0]
        transcript_history = _parse_transcript_history(visit.get("transcript"))
        doctor_name = await self._fetch_doctor_name(visit.get("doctor_id"))
        patient = (
            await self.fetch_patient(visit.get("patient_id"), doctor_id=doctor_id)
            if visit.get("patient_id")
            else {}
        )
        return {
            **visit,
            "transcript_history": transcript_history,
            "doctor_name": doctor_name,
            "patient": patient,
        }

    async def mark_visit_finalizing(self, visit_id: str) -> None:
        """Record the handoff from live capture to AI review."""

        if self.client is None:
            return
        if not _is_uuid_like(visit_id):
            logger.warning("Skipping finalizing update for non-UUID visit_id.", extra={"visit_id": visit_id})
            return
        self.client.table("visits").update(
            {
                "status": VISIT_STATUS_AWAITING_REVIEW,
                "updated_at": datetime.now(timezone.utc).isoformat(),
            }
        ).eq("id", visit_id).execute()

    async def update_visit_soap(
        self,
        visit_id: str,
        doctor_id: str,
        soap_json: dict[str, Any],
    ) -> dict[str, Any]:
        """Persist a manual SOAP edit using the service-role client and return the updated row."""

        if self.client is None:
            return {}
        if not _is_uuid_like(visit_id) or not _is_uuid_like(doctor_id):
            logger.warning(
                "Skipping manual SOAP update for non-UUID identifiers.",
                extra={"visit_id": visit_id, "doctor_id": doctor_id},
            )
            return {}

        response = (
            self.client.table("visits")
            .update(
                {
                    "soap_json": soap_json,
                    "updated_at": datetime.now(timezone.utc).isoformat(),
                }
            )
            .eq("id", visit_id)
            .eq("doctor_id", doctor_id)
            .execute()
        )
        rows = response.data or []
        if not rows:
            return {}
        return await self.fetch_visit_details(visit_id, doctor_id=doctor_id)

    async def complete_visit(self, visit_id: str, doctor_id: str) -> dict[str, Any]:
        """Mark a visit as completed for the authenticated doctor and return the updated visit."""

        if self.client is None:
            return {}
        if not _is_uuid_like(visit_id) or not _is_uuid_like(doctor_id):
            logger.warning(
                "Skipping visit completion for non-UUID identifiers.",
                extra={"visit_id": visit_id, "doctor_id": doctor_id},
            )
            return {}

        last_error: Exception | None = None
        for terminal_status in _dedupe_statuses(VISIT_TERMINAL_STATUSES):
            try:
                response = (
                    self.client.table("visits")
                    .update(
                        {
                            "status": terminal_status,
                            "updated_at": datetime.now(timezone.utc).isoformat(),
                        }
                    )
                    .eq("id", visit_id)
                    .eq("doctor_id", doctor_id)
                    .execute()
                )
                rows = response.data or []
                if not rows:
                    return {}
                return await self.fetch_visit_details(visit_id, doctor_id=doctor_id)
            except Exception as error:
                last_error = error
                if not _is_invalid_visit_status_error(error, terminal_status):
                    raise

        if last_error is not None:
            raise last_error
        return {}

    async def persist_soap_note(
        self,
        visit_id: str,
        soap_note: SoapNote,
        billing_codes: list[dict[str, str]] | None = None,
    ) -> None:
        """Persist the validated SOAP and mark the visit as finalized."""

        if self.client is None:
            return
        if not _is_uuid_like(visit_id):
            logger.warning("Skipping SOAP persistence for non-UUID visit_id.", extra={"visit_id": visit_id})
            return
        self.client.table("visits").update(
            {
                "status": VISIT_STATUS_APPROVED,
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
        return _normalize_embedding(np.asarray(raw_voiceprint, dtype=np.float32))
    if isinstance(raw_voiceprint, str):
        try:
            import json

            return _normalize_embedding(np.asarray(json.loads(raw_voiceprint), dtype=np.float32))
        except Exception:
            return None
    return None


def _encode_wav_bytes(audio: np.ndarray, sample_rate: int) -> bytes:
    """Serialize a NumPy waveform into in-memory WAV bytes."""

    import soundfile as sf

    buffer = io.BytesIO()
    sf.write(buffer, audio, sample_rate, format="WAV")
    return buffer.getvalue()


def _build_patient_fallback_query(client: Client, patient_id: str, doctor_id: str | None):
    """Build the reduced patient projection used before optional columns exist."""

    query = client.table("patients").select(PATIENT_SELECT_BASE_COLUMNS).eq("id", patient_id)
    if doctor_id and _is_uuid_like(doctor_id):
        query = query.eq("primary_doctor_id", doctor_id)
    return query.limit(1)


def _auth_attr(user: Any, key: str) -> Any:
    """Read attributes from Supabase auth user objects or dict-like payloads."""

    if isinstance(user, dict):
        return user.get(key)
    return getattr(user, key, None)


def _cosine_similarity(left: np.ndarray, right: np.ndarray) -> float:
    """Compute cosine similarity for speaker embeddings."""

    left = _normalize_embedding(left)
    right = _normalize_embedding(right)
    left_norm = np.linalg.norm(left)
    right_norm = np.linalg.norm(right)
    if left_norm == 0 or right_norm == 0:
        return -1.0
    return float(np.dot(left, right) / (left_norm * right_norm))


def _normalize_embedding(embedding: np.ndarray) -> np.ndarray:
    flattened = np.asarray(embedding, dtype=np.float32).reshape(-1)
    norm = float(np.linalg.norm(flattened))
    if norm <= 0:
        raise ValueError("Embedding norm must be greater than zero.")
    return flattened / norm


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


def _is_missing_column_error(error: Exception, table_name: str) -> bool:
    """Detect optional-column schema mismatches from PostgREST and Postgres."""

    message = str(error).lower()
    return (
        f"column {table_name}." in message
        or f"column of '{table_name}'" in message
        or "schema cache" in message
        or "does not exist" in message
        or "pgrst204" in message
    )


def _is_invalid_visit_status_error(error: Exception, status_value: str) -> bool:
    """Detect enum-value errors when the database status type lacks a newly added label."""

    message = str(error).lower()
    return "invalid input value for enum visit_status" in message and f'"{status_value.lower()}"' in message


def _dedupe_statuses(statuses: list[str]) -> list[str]:
    """Preserve order while dropping duplicate configured statuses."""

    unique_statuses: list[str] = []
    seen: set[str] = set()
    for status in statuses:
        normalized = status.strip()
        if not normalized or normalized in seen:
            continue
        seen.add(normalized)
        unique_statuses.append(normalized)
    return unique_statuses


def _is_uuid_like(value: str) -> bool:
    """Return True when the supplied identifier parses as a UUID."""

    try:
        UUID(str(value))
        return True
    except Exception:
        return False
