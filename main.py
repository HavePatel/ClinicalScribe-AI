"""FastAPI entrypoint for real-time medical transcription and SOAP generation."""

from __future__ import annotations

import asyncio
import json
import os
import time
from contextlib import suppress
from datetime import datetime
from time import perf_counter

from dotenv import load_dotenv
from fastapi import (
    Depends,
    FastAPI,
    File,
    Form,
    Header,
    HTTPException,
    Query,
    Response,
    UploadFile,
    WebSocket,
    WebSocketDisconnect,
    status,
)
from fastapi.middleware.cors import CORSMiddleware
from pydantic import BaseModel, Field

load_dotenv()

from pipeline.audio_handler import (
    FINAL_PASS_CONTEXT_SECONDS,
    VisitSession,
    audio_is_silent,
    build_contextual_segment,
    extract_audio_window,
    save_recovery_audio,
    validate_audio_chunk,
)
from pipeline.stitcher import ClinicalPipeline, ProcessingFailure
from services.groq_service import GroqService
from services.pdf_service import PDFService
from services.supabase_client import SupabaseService
from services.voiceprint_service import (
    VoiceprintConfigurationError,
    VoiceprintService,
    VoiceprintServiceError,
    VoiceprintValidationError,
)
from utils.logger import get_logger

logger = get_logger("clinical_scribe.main")
app = FastAPI(title="ClinicalScribe AI")

HEARTBEAT_SECONDS = int(os.getenv("HEARTBEAT_SECONDS", "10"))
SESSION_GRACE_SECONDS = int(os.getenv("SESSION_GRACE_SECONDS", "60"))
FRONTEND_ORIGINS = [
    origin.strip()
    for origin in os.getenv(
        "FRONTEND_ORIGINS",
        "http://localhost:3000,http://127.0.0.1:3000",
    ).split(",")
    if origin.strip()
]
FRONTEND_ORIGIN_REGEX = os.getenv(
    "FRONTEND_ORIGIN_REGEX",
    r"https?://(localhost|127\.0\.0\.1)(:\d+)?$",
)
LLM_PROVIDER = os.getenv("LLM_PROVIDER", "groq").lower()

supabase_service = SupabaseService()
# Instantiate LLM service based on provider
llm_service = GroqService()
logger.info("Using Groq LLM for SOAP generation")

pdf_service = PDFService()
voiceprint_service = VoiceprintService()
sessions: dict[str, VisitSession] = {}
DOCTOR_PROVISION_TTL_SECONDS = int(os.getenv("DOCTOR_PROVISION_TTL_SECONDS", "3600"))
doctor_provision_cache: dict[str, float] = {}

class CreatePatientRequest(BaseModel):
    """Payload used by the dashboard create-patient flow."""

    name: str = Field(min_length=1)
    age: int | None = Field(default=None, ge=0, le=130)
    gender: str | None = None
    blood_type: str | None = None
    phone: str | None = None


class UpdateDoctorProfileRequest(BaseModel):
    """Payload used by settings/profile updates."""

    hospital_name: str = ""
    medical_specialty: str = ""
    name: str | None = None


class UpdateSoapRequest(BaseModel):
    """Payload used by manual SOAP review/edit workflows."""

    soap_json: dict = Field(default_factory=dict)


def age_to_birthdate(age: int | None) -> str | None:
    """Approximate a birthdate when the UI only collects age."""

    if age is None:
        return None
    today = datetime.utcnow().date()
    return today.replace(year=today.year - age).isoformat()


app.add_middleware(
    CORSMiddleware,
    allow_origins=FRONTEND_ORIGINS,
    allow_origin_regex=FRONTEND_ORIGIN_REGEX,
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)


async def require_doctor(authorization: str | None = Header(default=None)) -> dict:
    """Validate the caller's Supabase bearer token."""

    if not authorization or not authorization.lower().startswith("bearer "):
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Missing bearer token.")

    token = authorization.split(" ", 1)[1].strip()
    try:
        doctor = await supabase_service.verify_doctor_token(token)
    except ValueError as error:
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail=str(error)) from error
    except Exception as error:
        logger.exception("Doctor authentication failed.")
        raise HTTPException(status_code=status.HTTP_401_UNAUTHORIZED, detail="Invalid bearer token.") from error

    metadata = doctor.get("user_metadata") or {}
    await ensure_doctor_record_cached(
        doctor_id=doctor["id"],
        email=doctor.get("email"),
        name=metadata.get("full_name") or metadata.get("name"),
    )
    return doctor


async def require_websocket_doctor(websocket: WebSocket) -> dict | None:
    """Authenticate websocket callers using the `token` query parameter."""

    token = websocket.query_params.get("token", "").strip()
    if not token:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return None

    try:
        doctor = await supabase_service.verify_doctor_token(token)
    except Exception:
        await websocket.close(code=status.WS_1008_POLICY_VIOLATION)
        return None

    metadata = doctor.get("user_metadata") or {}
    await ensure_doctor_record_cached(
        doctor_id=doctor["id"],
        email=doctor.get("email"),
        name=metadata.get("full_name") or metadata.get("name"),
    )
    return doctor


async def ensure_doctor_record_cached(
    *,
    doctor_id: str,
    email: str | None = None,
    name: str | None = None,
) -> None:
    """Throttle doctor upserts so authenticated traffic does not reprovision every request."""

    now = time.monotonic()
    last_provisioned_at = doctor_provision_cache.get(doctor_id)
    if last_provisioned_at is not None and (now - last_provisioned_at) < DOCTOR_PROVISION_TTL_SECONDS:
        return

    await supabase_service.ensure_doctor_record(
        doctor_id=doctor_id,
        email=email,
        name=name,
    )
    doctor_provision_cache[doctor_id] = now


async def safe_send_json(websocket: WebSocket, payload: dict) -> bool:
    """Best-effort websocket send that becomes a no-op once the socket is closed."""

    try:
        await websocket.send_json(payload)
        return True
    except Exception:
        logger.info("Skipped websocket send because connection is already closed.")
        return False


async def heartbeat_loop(websocket: WebSocket, stop_event: asyncio.Event) -> None:
    """Emit keepalive pings so the client can detect socket health."""

    while not stop_event.is_set():
        await asyncio.sleep(HEARTBEAT_SECONDS)
        if not await safe_send_json(websocket, {"type": "ping", "ts": time.time()}):
            stop_event.set()
            return


async def session_reaper(visit_id: str, stop_event: asyncio.Event) -> None:
    """Expire abandoned sessions after a reconnect grace period."""

    while not stop_event.is_set():
        await asyncio.sleep(1)
        session = sessions.get(visit_id)
        if session is None:
            return
        if time.monotonic() - session.last_client_seen > SESSION_GRACE_SECONDS:
            await session.audio_buffer.reset()
            sessions.pop(visit_id, None)
            logger.info("Session expired", extra={"visit_id": visit_id})
            stop_event.set()
            return


async def persist_live_buffer_for_recovery(session: VisitSession, reason: str) -> None:
    """Persist the current audio buffer so dropped calls can be recovered."""

    audio_snapshot = await session.audio_buffer.snapshot()
    if audio_snapshot:
        save_recovery_audio(audio_snapshot, session.visit_id, reason, input_format=session.input_format)


async def process_visit_buffer(
    websocket: WebSocket,
    session: VisitSession,
    pipeline: ClinicalPipeline,
    audio_snapshot: bytes,
    input_format: str | None = None,
    clear_processing_task: bool = True,
    timestamp_offset: float = 0.0,
    emit_responses: bool = True,
    replace_existing: bool = False,
) -> bool:
    """Process one 5-second window without blocking the ingest loop."""

    started_at = perf_counter()
    resolved_input_format = input_format or session.input_format
    try:
        if not validate_audio_chunk(audio_snapshot, resolved_input_format):
            should_warn = session.register_skipped_chunk()
            logger.warning(
                "Skipping corrupted audio chunk",
                extra={
                    "visit_id": session.visit_id,
                    "input_format": resolved_input_format,
                    "chunk_size": len(audio_snapshot),
                    "skipped_chunk_count": session.skipped_chunk_count,
                    "received_chunk_count": session.received_chunk_count,
                    "corruption_rate": round(
                        session.skipped_chunk_count / max(session.received_chunk_count, 1),
                        3,
                    ),
                },
            )
            if should_warn:
                await safe_send_json(
                    websocket,
                    {
                        "type": "warning",
                        "visit_id": session.visit_id,
                        "message": "Audio corruption rate is elevated. The stream is continuing.",
                    },
                )
            return False

        stream_responses = await pipeline.process_audio_segment(
            audio_snapshot,
            input_format=resolved_input_format,
            timestamp_offset=timestamp_offset,
            replace_existing=replace_existing,
        )
        if emit_responses:
            for response in stream_responses:
                if not await safe_send_json(websocket, response.model_dump()):
                    return False
        return True
    except Exception as error:
        failure = error.args[0] if error.args else None
        if isinstance(failure, ProcessingFailure):
            await safe_send_json(
                websocket,
                {
                    "type": "recovery_saved",
                    "visit_id": session.visit_id,
                    "message": failure.message,
                    "recovery_path": failure.recovery_path,
                },
            )
        else:
            logger.warning(f"Audio processing pipeline failed: {error}", extra={"visit_id": session.visit_id, "error": str(error)})
        return False
    finally:
        if clear_processing_task:
            session.processing_task = None
        logger.info(
            "Chunk lifecycle complete",
            extra={"visit_id": session.visit_id, "latency_ms": round((perf_counter() - started_at) * 1000, 2)},
        )


async def process_buffered_window(
    websocket: WebSocket,
    session: VisitSession,
    pipeline: ClinicalPipeline,
    *,
    clear_processing_task: bool = True,
    emit_responses: bool = True,
    replace_existing: bool = False,
    force_from_start: bool = False,
) -> bool:
    """Build a decodable window from the full recording before handing it to STT."""

    full_audio = await session.full_session_audio.snapshot()
    if not full_audio:
        if clear_processing_task:
            session.processing_task = None
        return False

    start_seconds = 0.0 if force_from_start else max(session.processed_audio_seconds - FINAL_PASS_CONTEXT_SECONDS, 0.0)
    try:
        audio_window, effective_start_seconds, total_duration_seconds = extract_audio_window(
            full_audio,
            input_format=session.input_format,
            start_seconds=start_seconds,
        )
    except Exception as error:
        should_warn = session.register_skipped_chunk()
        logger.warning(
            "Failed to build buffered audio window",
            extra={
                "visit_id": session.visit_id,
                "error": str(error),
                "skipped_chunk_count": session.skipped_chunk_count,
                "received_chunk_count": session.received_chunk_count,
                "corruption_rate": round(session.skipped_chunk_count / max(session.received_chunk_count, 1), 3),
            },
        )
        if should_warn:
            await safe_send_json(
                websocket,
                {
                    "type": "warning",
                    "visit_id": session.visit_id,
                    "message": "Audio corruption rate is elevated. The stream is continuing.",
                },
            )
        if clear_processing_task:
            session.processing_task = None
        return False

    processed = await process_visit_buffer(
        websocket,
        session,
        pipeline,
        audio_window,
        input_format="wav",
        clear_processing_task=clear_processing_task,
        timestamp_offset=0.0 if force_from_start else session.processed_audio_seconds - effective_start_seconds,
        emit_responses=emit_responses,
        replace_existing=replace_existing,
    )
    if processed and total_duration_seconds > session.processed_audio_seconds:
        session.processed_audio_seconds = total_duration_seconds
        session.reset_processing_window()
    return processed


async def process_pending_segments(
    websocket: WebSocket,
    session: VisitSession,
    pipeline: ClinicalPipeline,
) -> None:
    """Drain queued self-contained segments sequentially for reliable local testing."""

    try:
        while True:
            raw_segment = await session.next_segment()
            if raw_segment is None:
                return

            # FIX 3: Partial chunk protection - validate segment before processing
            if not validate_audio_chunk(raw_segment, session.input_format):
                continue  # Skip invalid segments

            audio_snapshot, timestamp_offset = build_contextual_segment(
                previous_segment=session.previous_segment_bytes,
                current_segment=raw_segment,
                input_format=session.input_format,
            )

            # FIX 4: Pipeline crash prevention for segments
            try:
                await process_visit_buffer(
                    websocket,
                    session,
                    pipeline,
                    audio_snapshot,
                    clear_processing_task=False,
                    timestamp_offset=timestamp_offset,
                )
            except Exception as error:
                logger.warning(f"Failed to process audio segment: {error}", extra={"visit_id": session.visit_id, "error": str(error)})
                # Continue processing other segments

            session.previous_segment_bytes = raw_segment
    finally:
        session.processing_task = None


async def flush_buffered_audio(
    websocket: WebSocket,
    session: VisitSession,
    pipeline: ClinicalPipeline,
) -> None:
    """Force-process any buffered audio that has not yet crossed the size threshold."""

    buffered_size = await session.audio_buffer.size()
    if buffered_size <= 0:
        return
    await session.audio_buffer.reset()
    await process_buffered_window(websocket, session, pipeline)


def apply_stream_config(session: VisitSession, text: str) -> bool:
    """Apply optional per-connection audio metadata from the client."""

    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return False

    if payload.get("type") != "CONFIG":
        return False

    session.input_format = str(payload.get("audio_format", session.input_format)).lower()
    session.stream_mode = str(payload.get("stream_mode", session.stream_mode)).lower()
    chunk_ms = payload.get("chunk_ms")
    if isinstance(chunk_ms, int) and chunk_ms > 0:
        session.configured_chunk_ms = chunk_ms
    return True


def is_finish_message(text: str) -> bool:
    try:
        payload = json.loads(text)
    except json.JSONDecodeError:
        return False
    return payload.get("action") == "FINISH" or payload.get("type") == "FINISH_VISIT"


@app.get("/health")
async def healthcheck() -> dict[str, str]:
    """Readiness probe for orchestration and local smoke tests."""

    return {"status": "ok"}


@app.get("/doctors/me")
async def get_doctor_profile(doctor: dict = Depends(require_doctor)) -> dict:
    """Return the authenticated doctor profile for the frontend shell."""

    profile = await supabase_service.fetch_doctor_profile(doctor["id"])
    return {"doctor_id": doctor["id"], "email": doctor.get("email"), **profile}


@app.put("/doctors/me")
async def update_doctor_profile(
    payload: UpdateDoctorProfileRequest,
    doctor: dict = Depends(require_doctor),
) -> dict:
    """Persist settings updates for the authenticated doctor."""

    profile = await supabase_service.update_doctor_profile(
        doctor["id"],
        name=payload.name,
        email=doctor.get("email"),
        hospital_name=payload.hospital_name,
        medical_specialty=payload.medical_specialty,
    )
    await supabase_service.log_audit_event(
        action="doctor_profile_updated",
        doctor_id=doctor["id"],
        payload={
            "hospital_name": payload.hospital_name,
            "medical_specialty": payload.medical_specialty,
        },
    )
    return {"doctor_id": doctor["id"], "email": doctor.get("email"), **profile}


@app.get("/patients/{patient_id}")
async def get_patient(patient_id: str, doctor: dict = Depends(require_doctor)) -> dict:
    """Return patient metadata for the frontend header and static risk cards."""

    patient = await supabase_service.fetch_patient(patient_id, doctor_id=doctor["id"])
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    return patient


@app.get("/patients")
async def list_patients(doctor: dict = Depends(require_doctor)) -> list[dict]:
    """Return the authenticated doctor's patient roster."""

    return await supabase_service.list_patients_for_doctor(doctor["id"])


@app.get("/patients/search")
async def search_patients(
    q: str = Query(default=""),
    doctor: dict = Depends(require_doctor),
) -> list[dict]:
    """Run a fuzzy patient roster search by id or name."""

    return await supabase_service.search_patients_for_doctor(doctor["id"], q)


@app.get("/queue")
async def list_active_queue(doctor: dict = Depends(require_doctor)) -> list[dict]:
    """Return the authenticated doctor's non-completed visit queue with patient details."""

    return await supabase_service.list_active_visits_for_doctor(doctor["id"])


@app.post("/patients")
async def create_patient(payload: CreatePatientRequest, doctor: dict = Depends(require_doctor)) -> dict:
    """Create a patient row owned by the authenticated doctor."""

    patient = await supabase_service.create_patient_for_doctor(
        doctor["id"],
        name=payload.name,
        age=payload.age,
        gender=payload.gender,
        blood_type=payload.blood_type,
        phone=payload.phone,
        date_of_birth=age_to_birthdate(payload.age),
        allergies=[],
        history="",
    )
    if not patient:
        raise HTTPException(status_code=500, detail="Patient could not be created.")
    await supabase_service.log_audit_event(
        action="patient_created",
        doctor_id=doctor["id"],
        payload={"patient_id": patient.get("id"), "name": patient.get("name")},
    )
    return patient


@app.get("/patients/{patient_id}/visits")
async def list_patient_visits(patient_id: str, doctor: dict = Depends(require_doctor)) -> list[dict]:
    """Return one patient's visits for the authenticated doctor."""

    return await supabase_service.list_visits_for_patient(patient_id, doctor["id"])


@app.get("/patients/{patient_id}/export-ehr")
async def export_patient_ehr(patient_id: str, doctor: dict = Depends(require_doctor)) -> Response:
    """Return a downloadable patient summary PDF with demographics and recent visit history."""
    try:
        visits = await supabase_service.list_visits_for_patient(patient_id, doctor["id"])
        patient = await supabase_service.fetch_patient_export_record(patient_id, doctor_id=doctor["id"])
        if not patient and visits:
            logger.info(
                "Scoped patient lookup failed during EHR export; retrying unscoped fetch because visits exist.",
                extra={"patient_id": patient_id, "doctor_id": doctor["id"], "visit_count": len(visits)},
            )
            patient = await supabase_service.fetch_patient_export_record(patient_id)
        if not patient:
            raise HTTPException(status_code=404, detail="Patient not found")

        # This report is patient-scoped, so we always aggregate using patient_id, never visit_id.
        safe_patient = {
            **patient,
            "allergies": patient.get("allergies") or ["No known clinical history"],
            "history": patient.get("history") or "No known clinical history",
            "immunizations": patient.get("immunizations") or ["Not Documented"],
        }
        doctor_profile = await supabase_service.fetch_doctor_profile(doctor["id"])
        pdf_bytes = pdf_service.render_patient_summary_pdf(
            patient=safe_patient,
            visits=(visits or [])[:5],
            doctor_profile=doctor_profile,
        )
        filename = f"patient-{patient_id}-ehr-summary.pdf"
        headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
        return Response(content=pdf_bytes, media_type="application/pdf", headers=headers)
    except HTTPException:
        raise
    except Exception as error:
        logger.exception(
            "EHR export compilation failed",
            extra={"patient_id": patient_id, "doctor_id": doctor["id"], "error": str(error)},
        )
        raise HTTPException(status_code=500, detail="EHR report could not be compiled.") from error


@app.get("/visits/ensure/{visit_id}")
async def ensure_visit(
    visit_id: str,
    patient_id: str | None = Query(default=None),
    doctor: dict = Depends(require_doctor),
) -> dict[str, str | bool]:
    """Ensure the visit row exists and belongs to the authenticated doctor."""

    try:
        created = await supabase_service.ensure_visit_exists(
            visit_id,
            doctor_id=doctor["id"],
            patient_id=patient_id,
        )
    except PermissionError as error:
        raise HTTPException(status_code=status.HTTP_403_FORBIDDEN, detail=str(error)) from error

    visit = await supabase_service.fetch_visit_details(visit_id, doctor_id=doctor["id"])
    if not visit:
        raise HTTPException(status_code=404, detail="Visit is not available for this doctor.")
    return {"ok": True, "created": created, "visit_id": visit_id}


@app.get("/visits/{visit_id}")
async def get_visit(visit_id: str, doctor: dict = Depends(require_doctor)) -> dict:
    """Return one visit with parsed transcript history and summary artifacts."""

    visit = await supabase_service.fetch_visit_details(visit_id, doctor_id=doctor["id"])
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")
    return visit


@app.post("/visits/{visit_id}/complete")
async def complete_visit(visit_id: str, doctor: dict = Depends(require_doctor)) -> dict:
    """Mark a visit as completed so it falls out of the active dashboard queue."""

    visit = await supabase_service.fetch_visit_details(visit_id, doctor_id=doctor["id"])
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")

    completed_visit = await supabase_service.complete_visit(visit_id, doctor["id"])
    if not completed_visit:
        raise HTTPException(status_code=403, detail="Visit completion was rejected for this doctor.")

    await supabase_service.log_audit_event(
        action="visit_completed",
        visit_id=visit_id,
        doctor_id=doctor["id"],
        payload={"patient_id": completed_visit.get("patient_id")},
    )
    return completed_visit


@app.post("/visits/{visit_id}/update-soap")
async def update_visit_soap(
    visit_id: str,
    payload: UpdateSoapRequest,
    doctor: dict = Depends(require_doctor),
) -> dict:
    """Persist a manually reviewed SOAP note and return the updated visit row."""

    visit = await supabase_service.fetch_visit_details(visit_id, doctor_id=doctor["id"])
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")

    existing_soap = visit.get("soap_json") or {}
    merged_soap = {**existing_soap, **payload.soap_json}
    updated_visit = await supabase_service.update_visit_soap(
        visit_id=visit_id,
        doctor_id=doctor["id"],
        soap_json=merged_soap,
    )
    if not updated_visit:
        raise HTTPException(status_code=403, detail="Visit update was rejected for this doctor.")

    await supabase_service.log_audit_event(
        action="soap_manually_edited",
        visit_id=visit_id,
        doctor_id=doctor["id"],
        payload={"edited_fields": sorted(payload.soap_json.keys())},
    )
    return updated_visit


@app.put("/visits/{visit_id}/soap")
async def update_visit_soap_alias(
    visit_id: str,
    payload: UpdateSoapRequest,
    doctor: dict = Depends(require_doctor),
) -> dict:
    """Compatibility alias for existing SOAP edit clients."""

    return await update_visit_soap(visit_id=visit_id, payload=payload, doctor=doctor)


@app.get("/visits/{visit_id}/soap.pdf")
async def get_visit_soap_pdf(visit_id: str, doctor: dict = Depends(require_doctor)) -> Response:
    """Return a downloadable SOAP PDF using current visit and patient metadata."""

    visit = await supabase_service.fetch_visit_details(visit_id, doctor_id=doctor["id"])
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")

    patient = visit.get("patient") or {}
    pdf_bytes = pdf_service.render_visit_soap_pdf(patient=patient, visit=visit)
    filename = f"visit-{visit_id}-soap.pdf"
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    return Response(content=pdf_bytes, media_type="application/pdf", headers=headers)


@app.post("/api/enroll-voice")
async def enroll_voice(
    audio: UploadFile = File(...),
    audio_format: str = Form(default="webm"),
    doctor: dict = Depends(require_doctor),
) -> dict[str, str | int]:
    """Capture and persist the doctor's voiceprint embedding."""

    audio_bytes = await audio.read()
    if not audio_bytes:
        raise HTTPException(status_code=status.HTTP_400_BAD_REQUEST, detail="Enrollment audio is empty.")

    try:
        embedding = await voiceprint_service.generate_embedding(audio_bytes, input_format=audio_format)
    except VoiceprintValidationError as error:
        raise HTTPException(
            status_code=status.HTTP_400_BAD_REQUEST,
            detail=str(error),
        ) from error
    except VoiceprintConfigurationError as error:
        raise HTTPException(
            status_code=status.HTTP_503_SERVICE_UNAVAILABLE,
            detail=str(error),
        ) from error
    except VoiceprintServiceError as error:
        raise HTTPException(
            status_code=status.HTTP_500_INTERNAL_SERVER_ERROR,
            detail="Voice enrollment failed while generating the speaker embedding.",
        ) from error

    await supabase_service.save_doctor_voiceprint(doctor["id"], embedding)
    await supabase_service.log_audit_event(
        action="doctor_voice_enrolled",
        doctor_id=doctor["id"],
        payload={"embedding_dimensions": len(embedding)},
    )
    return {"status": "ok", "doctor_id": doctor["id"], "embedding_dimensions": len(embedding)}


@app.post("/enroll-voice")
async def enroll_voice_alias(
    audio: UploadFile = File(...),
    audio_format: str = Form(default="webm"),
    doctor: dict = Depends(require_doctor),
) -> dict[str, str | int]:
    """Compatibility alias for clients hitting the non-prefixed enrollment route."""

    return await enroll_voice(audio=audio, audio_format=audio_format, doctor=doctor)


@app.websocket("/ws/stream/{visit_id}")
async def stream_audio_websocket(websocket: WebSocket, visit_id: str) -> None:
    """Receive live audio, buffer it, and emit enriched transcript artifacts."""

    doctor = await require_websocket_doctor(websocket)
    if doctor is None:
        return

    await websocket.accept()
    session = sessions.setdefault(visit_id, VisitSession(visit_id=visit_id))
    pipeline = ClinicalPipeline(
        visit_id=visit_id,
        supabase_service=supabase_service,
        groq_service=llm_service,
    )
    heartbeat_stop = asyncio.Event()
    heartbeat_task = asyncio.create_task(heartbeat_loop(websocket, heartbeat_stop))
    reaper_task = asyncio.create_task(session_reaper(visit_id, heartbeat_stop))

    try:
        while True:
            message = await websocket.receive()
            session.touch()

            if message["type"] == "websocket.disconnect":
                raise WebSocketDisconnect

            if text := message.get("text"):
                if apply_stream_config(session, text):
                    await safe_send_json(
                        websocket,
                        {
                            "type": "config_ack",
                            "visit_id": visit_id,
                            "audio_format": session.input_format,
                            "stream_mode": session.stream_mode,
                        },
                    )
                    continue
                try:
                    if session.processing_task is not None:
                        await session.processing_task
                    elif session.stream_mode != "segment":
                        await flush_buffered_audio(websocket, session, pipeline)
                    if is_finish_message(text):
                        await process_buffered_window(
                            websocket,
                            session,
                            pipeline,
                            emit_responses=False,
                            replace_existing=True,
                            force_from_start=True,
                        )
                    if await pipeline.handle_control_message(text):
                        await safe_send_json(websocket, {"type": "visit_finalizing", "visit_id": visit_id})
                        summary_payload = await supabase_service.fetch_visit_summary_payload(visit_id)
                        await safe_send_json(
                            websocket,
                            {
                                "type": "SUMMARY_READY",
                                "visit_id": visit_id,
                                "payload": summary_payload,
                            },
                        )
                except Exception as error:
                    logger.exception("Control message failed", extra={"visit_id": visit_id})
                    await safe_send_json(
                        websocket,
                        {
                            "type": "error",
                            "visit_id": visit_id,
                            "message": str(error) or "Control message failed.",
                        },
                    )
                continue

            chunk = message.get("bytes")
            if not chunk:
                logger.warning("Lost or empty audio packet", extra={"visit_id": visit_id})
                continue

            if not session.visit_bootstrapped:
                patient_id = websocket.query_params.get("patient_id")
                await supabase_service.ensure_visit_exists(
                    visit_id,
                    doctor_id=doctor["id"],
                    patient_id=patient_id,
                )
                session.visit_bootstrapped = True

            # FIX 5: WebSocket stability - wrap audio processing in try/catch
            try:
                if session.mark_audio_activity(silent=audio_is_silent(chunk, input_format=session.input_format)):
                    await safe_send_json(websocket, {"type": "warning", "message": "No audio detected"})

                session.register_received_chunk()
                if session.stream_mode == "segment":
                    await session.enqueue_segment(chunk)
                    await session.full_session_audio.append(chunk)
                    if session.processing_task is None:
                        session.processing_task = asyncio.create_task(
                            process_pending_segments(websocket, session, pipeline)
                        )
                    continue

                await session.audio_buffer.append(chunk)
                await session.full_session_audio.append(chunk)

                buffered_size = await session.audio_buffer.size()
                if session.processing_task is None and session.ready_for_processing(buffered_size):
                    await session.audio_buffer.reset()
                    logger.info(
                        "Processing buffered audio window",
                        extra={
                            "visit_id": visit_id,
                            "buffered_size_bytes": buffered_size,
                            "buffered_chunk_count": session.buffered_chunk_count,
                        },
                    )
                    session.processing_task = asyncio.create_task(
                        process_buffered_window(websocket, session, pipeline)
                    )
            except Exception as error:
                logger.warning(f"Audio processing error for chunk: {error}", extra={"visit_id": visit_id, "error": str(error)})
    except WebSocketDisconnect:
        logger.info("Client disconnected", extra={"visit_id": visit_id})
        if session.processing_task is not None:
            with suppress(asyncio.CancelledError):
                await session.processing_task

        try:
            remaining_audio_size = await session.audio_buffer.size()
            if remaining_audio_size > 0:
                logger.info("Processing final buffered audio on disconnect", extra={"visit_id": visit_id, "buffer_size": remaining_audio_size})
                await session.audio_buffer.reset()
                await process_buffered_window(websocket, session, pipeline, clear_processing_task=False)
        except Exception as error:
            logger.warning(f"Failed to process final buffered audio: {error}", extra={"visit_id": visit_id, "error": str(error)})

        try:
            full_audio = await session.full_session_audio.snapshot()
            if full_audio and len(full_audio) > 1024:
                logger.info("Processing final full pass transcription", extra={"visit_id": visit_id, "audio_size_bytes": len(full_audio)})
                await process_buffered_window(
                    websocket,
                    session,
                    pipeline,
                    clear_processing_task=False,
                    emit_responses=False,
                    replace_existing=True,
                    force_from_start=True,
                )
        except Exception as error:
            logger.warning(f"Failed to process final full pass: {error}", extra={"visit_id": visit_id, "error": str(error)})

        if session.stream_mode == "segment":
            while session.has_pending_segments():
                audio_snapshot = await session.next_segment()
                if audio_snapshot:
                    save_recovery_audio(
                        audio_snapshot,
                        session.visit_id,
                        "disconnect_segment",
                        input_format=session.input_format,
                    )
        else:
            await persist_live_buffer_for_recovery(session, "disconnect")
    except Exception:
        logger.exception("Unhandled websocket failure", extra={"visit_id": visit_id})
        with suppress(Exception):
            await safe_send_json(
                websocket,
                {"type": "error", "visit_id": visit_id, "message": "Internal server error"},
            )
    finally:
        heartbeat_stop.set()
        if session.processing_task is not None:
            with suppress(asyncio.CancelledError):
                await session.processing_task
        for task in (heartbeat_task, reaper_task):
            task.cancel()
            with suppress(asyncio.CancelledError):
                await task


if __name__ == "__main__":
    import uvicorn

    uvicorn.run("main:app", host="0.0.0.0", port=8000, reload=True)
