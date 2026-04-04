"""Temporal alignment and clinical enrichment pipeline."""

from __future__ import annotations

import asyncio
import json
import os
import re
from dataclasses import dataclass
from time import perf_counter
from typing import Literal

from models.schemas import EntityType, FinishSignal, MedicalEntity, StreamResponse
from pipeline.audio_handler import save_recovery_audio
from pipeline.diarizer import PyannoteDiarizer, SpeakerSegment
from pipeline.transcriber import GroqTranscriber, TranscriptSegment
from services.groq_service import GroqService
from services.supabase_client import SupabaseService
from utils.logger import get_logger


logger = get_logger("clinical_scribe.stitcher")
DIARIZATION_TIMEOUT_SECONDS = float(os.getenv("DIARIZATION_TIMEOUT_SECONDS", "8"))
SPEAKER_MEMORY_CONFIDENCE_THRESHOLD = float(os.getenv("SPEAKER_MEMORY_CONFIDENCE_THRESHOLD", "0.55"))

MEDICAL_PATTERNS: dict[EntityType, list[re.Pattern[str]]] = {
    EntityType.MEDICATION: [
        re.compile(r"\b(?:metformin|insulin|ibuprofen|paracetamol|acetaminophen|amoxicillin)\b", re.I),
    ],
    EntityType.SYMPTOM: [
        re.compile(r"\b(?:pain|cough|fever|fatigue|headache|nausea|dizziness|shortness of breath)\b", re.I),
    ],
    EntityType.CONDITION: [
        re.compile(r"\b(?:diabetes|hypertension|asthma|migraine|infection|anxiety|depression)\b", re.I),
    ],
}


@dataclass
class ProcessingFailure:
    """Represents a chunk-processing failure that triggered recovery persistence."""

    recovery_path: str
    message: str


def calculate_overlap(left_start: float, left_end: float, right_start: float, right_end: float) -> float:
    """Return overlap duration in seconds between two intervals."""

    return max(0.0, min(left_end, right_end) - max(left_start, right_start))


def extract_medical_entities(text: str) -> list[MedicalEntity]:
    """Apply lightweight regex-based NER to live transcript text."""

    entities: list[MedicalEntity] = []
    seen: set[tuple[str, EntityType]] = set()

    for entity_type, patterns in MEDICAL_PATTERNS.items():
        for pattern in patterns:
            for match in pattern.finditer(text):
                key = (match.group(0).lower(), entity_type)
                if key in seen:
                    continue
                seen.add(key)
                entities.append(MedicalEntity(text=match.group(0), type=entity_type))

    return entities


class ClinicalPipeline:
    """Coordinate STT, diarization, overlap stitching, and SOAP finalization."""

    def __init__(
        self,
        visit_id: str,
        supabase_service: SupabaseService,
        groq_service: GroqService,
        transcriber: GroqTranscriber | None = None,
        diarizer: PyannoteDiarizer | None = None,
    ) -> None:
        self.visit_id = visit_id
        self.supabase_service = supabase_service
        self.groq_service = groq_service
        self.transcriber = transcriber or GroqTranscriber()
        self.diarizer = diarizer or PyannoteDiarizer()
        self.doctor_match_threshold = float(os.getenv("DOCTOR_MATCH_THRESHOLD", "0.65"))
        self.speaker_role_cache: dict[str, Literal["Doctor", "Patient", "Unknown"]] = {}
        self.speaker_confidence_cache: dict[str, float] = {}
        self.doctor_speaker_label: str | None = None
        self.last_detected_speaker: Literal["Doctor", "Patient", "Unknown"] = "Unknown"
        self.last_detected_confidence: float = 0.0

    async def process_audio_segment(
        self,
        audio_bytes: bytes,
        input_format: str = "webm",
        timestamp_offset: float = 0.0,
        replace_existing: bool = False,
    ) -> list[StreamResponse]:
        """Process one buffered chunk through STT, diarization, and enrichment."""

        started_at = perf_counter()
        transcript_task = asyncio.create_task(
            self.transcriber.transcribe(audio_bytes, input_format=input_format)
        )
        diarization_task = asyncio.create_task(
            self.diarizer.diarize(audio_bytes, input_format=input_format)
        )

        transcript_result = await transcript_task
        try:
            diarization_result = await asyncio.wait_for(
                diarization_task,
                timeout=DIARIZATION_TIMEOUT_SECONDS,
            )
        except asyncio.TimeoutError as error:
            diarization_task.cancel()
            diarization_result = error

        if isinstance(transcript_result, Exception):
            error = transcript_result
            logger.exception(
                "Chunk processing failed during transcription",
                extra={"visit_id": self.visit_id, "input_format": input_format},
            )
            recovery_path = save_recovery_audio(
                audio_bytes,
                self.visit_id,
                "chunk_processing_failure",
                input_format=input_format,
            )
            raise RuntimeError(
                ProcessingFailure(
                    recovery_path=str(recovery_path),
                    message=str(error) or "Audio processing failed.",
                )
            ) from error
        transcript_segments = transcript_result

        diarization_segments: list[SpeakerSegment]
        if isinstance(diarization_result, Exception):
            logger.warning(
                "Diarization failed; falling back to generic speaker labels.",
                extra={
                    "visit_id": self.visit_id,
                    "input_format": input_format,
                    "error": str(diarization_result),
                },
            )
            diarization_segments = []
        else:
            diarization_segments = diarization_result

        responses = await self.stitch_segments(
            audio_bytes=audio_bytes,
            transcript_segments=transcript_segments,
            diarization_segments=diarization_segments,
            input_format=input_format,
            timestamp_offset=timestamp_offset,
        )
        try:
            if replace_existing:
                await self.supabase_service.replace_stream_responses(self.visit_id, responses)
            else:
                await self.supabase_service.save_stream_responses(self.visit_id, responses)
            for response in responses:
                if response.is_final:
                    await self.supabase_service.upsert_visit_progress(self.visit_id, response)
        except Exception:
            logger.exception(
                "Transcript persistence failed but streaming will continue.",
                extra={"visit_id": self.visit_id},
            )

        logger.info(
            "Processed chunk",
            extra={
                "visit_id": self.visit_id,
                "latency_ms": round((perf_counter() - started_at) * 1000, 2),
                "segment_count": len(responses),
            },
        )
        return responses

    async def stitch_segments(
        self,
        audio_bytes: bytes,
        transcript_segments: list[TranscriptSegment],
        diarization_segments: list[SpeakerSegment],
        input_format: str = "webm",
        timestamp_offset: float = 0.0,
    ) -> list[StreamResponse]:
        """Assign the best speaker to each STT segment using overlap, voiceprint, and session memory."""

        stitched: list[StreamResponse] = []

        for segment in transcript_segments:
            if segment.end <= timestamp_offset:
                continue

            segment_duration = max(segment.end - segment.start, 1e-6)
            best_speaker = "Unknown"
            best_ratio = 0.0

            for diarized in diarization_segments:
                overlap_seconds = calculate_overlap(
                    segment.start,
                    segment.end,
                    diarized.start,
                    diarized.end,
                )
                overlap_ratio = overlap_seconds / segment_duration
                if overlap_ratio > best_ratio:
                    best_ratio = overlap_ratio
                    best_speaker = diarized.speaker

            if best_ratio <= 0.5:
                best_speaker = "Unknown"

            speaker_identity: Literal["Doctor", "Patient", "Unknown"] = "Unknown"
            confidence = min(max(best_ratio, 0.0), 0.49)
            if best_speaker != "Unknown":
                speaker_identity = self.speaker_role_cache.get(best_speaker, "Unknown")
                confidence = self.speaker_confidence_cache.get(best_speaker, confidence)

                if speaker_identity == "Unknown":
                    doctor_score = await self.supabase_service.score_doctor_voice_match(
                        visit_id=self.visit_id,
                        audio_bytes=audio_bytes,
                        segment_start=segment.start,
                        segment_end=segment.end,
                        input_format=input_format,
                    )
                    if doctor_score is not None and doctor_score >= self.doctor_match_threshold:
                        speaker_identity = "Doctor"
                        confidence = min(max((doctor_score + best_ratio) / 2.0, 0.0), 0.99)
                        self.doctor_speaker_label = best_speaker
                        logger.info(
                            "Assigned speaker as Doctor.",
                            extra={
                                "visit_id": self.visit_id,
                                "speaker_label": best_speaker,
                                "doctor_match_score": round(doctor_score, 4),
                                "overlap_ratio": round(best_ratio, 4),
                            },
                        )
                    elif self.doctor_speaker_label and best_speaker != self.doctor_speaker_label:
                        speaker_identity = "Patient"
                        confidence = max(0.6, min(best_ratio, 0.85))
                        logger.info(
                            "Assigned speaker as Patient.",
                            extra={
                                "visit_id": self.visit_id,
                                "speaker_label": best_speaker,
                                "doctor_speaker_label": self.doctor_speaker_label,
                                "overlap_ratio": round(best_ratio, 4),
                            },
                        )
                    else:
                        speaker_identity = "Unknown"
                        confidence = min(max(best_ratio, 0.0), 0.49)
                        logger.info(
                            "Speaker remains unknown.",
                            extra={
                                "visit_id": self.visit_id,
                                "speaker_label": best_speaker,
                                "doctor_match_score": round(doctor_score, 4) if doctor_score is not None else None,
                                "overlap_ratio": round(best_ratio, 4),
                            },
                        )

                    self.speaker_role_cache[best_speaker] = speaker_identity
                    self.speaker_confidence_cache[best_speaker] = confidence

            if confidence < SPEAKER_MEMORY_CONFIDENCE_THRESHOLD and self.last_detected_confidence >= SPEAKER_MEMORY_CONFIDENCE_THRESHOLD:
                speaker_identity = self.last_detected_speaker
                confidence = max(confidence, min(self.last_detected_confidence, 0.85))
            elif confidence >= SPEAKER_MEMORY_CONFIDENCE_THRESHOLD:
                self.last_detected_speaker = speaker_identity
                self.last_detected_confidence = confidence

            stitched.append(
                StreamResponse(
                    visit_id=self.visit_id,
                    speaker=speaker_identity,
                    text=segment.text,
                    timestamp=max(0.0, segment.start - timestamp_offset),
                    entities=extract_medical_entities(segment.text),
                    confidence=round(confidence, 3),
                    is_final=True,
                )
            )

        return stitched

    async def handle_control_message(self, text: str) -> bool:
        """Handle finalization signals and atomically generate the SOAP artifact."""

        try:
            payload = FinishSignal.model_validate(json.loads(text))
        except Exception:
            return False

        if payload.action != "FINISH" and payload.type != "FINISH_VISIT":
            return False

        await self.supabase_service.log_audit_event(
            action="soap_generation_started",
            visit_id=self.visit_id,
            payload={"started_at": perf_counter()},
        )
        await self.supabase_service.mark_visit_finalizing(self.visit_id)
        transcript_rows = await self.supabase_service.fetch_full_transcript(self.visit_id)
        if not transcript_rows:
            logger.warning(
                "Skipping finalization because transcript rows are unavailable.",
                extra={"visit_id": self.visit_id},
            )
            await self.supabase_service.log_audit_event(
                action="visit_finalize_skipped",
                visit_id=self.visit_id,
                payload={"reason": "missing_transcript_rows"},
            )
            return True
        visit_context = await self.supabase_service.fetch_visit_context(self.visit_id)
        try:
            soap_note = await self.groq_service.generate_soap_note(
                visit_id=self.visit_id,
                transcript_rows=transcript_rows,
                visit_context=visit_context,
            )
            billing_codes = [code.model_dump() for code in soap_note.icd10_codes]
            await self.supabase_service.persist_soap_note(
                self.visit_id,
                soap_note,
                billing_codes=billing_codes,
            )
            await self.supabase_service.log_audit_event(
                action="visit_finalized",
                visit_id=self.visit_id,
                payload={"icd10_count": len(soap_note.icd10_codes)},
            )
            return True
        except Exception as error:
            await self.supabase_service.mark_visit_error(self.visit_id, str(error))
            raise
