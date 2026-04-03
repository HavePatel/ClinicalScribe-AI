"""FastAPI entrypoint for real-time medical transcription and SOAP generation."""

from __future__ import annotations

import asyncio
import json
import os
import time
from contextlib import suppress
from time import perf_counter

from dotenv import load_dotenv
from fastapi import FastAPI, HTTPException, Response, WebSocket, WebSocketDisconnect

load_dotenv()

from pipeline.audio_handler import (
    VisitSession,
    audio_is_silent,
    build_contextual_segment,
    save_recovery_audio,
)
from pipeline.stitcher import ClinicalPipeline, ProcessingFailure
from services.gemini_service import GeminiService
from services.pdf_service import PDFService
from services.supabase_client import SupabaseService
from utils.logger import get_logger

logger = get_logger("clinical_scribe.main")
app = FastAPI(title="ClinicalScribe AI")

HEARTBEAT_SECONDS = int(os.getenv("HEARTBEAT_SECONDS", "10"))
SESSION_GRACE_SECONDS = int(os.getenv("SESSION_GRACE_SECONDS", "60"))

supabase_service = SupabaseService()
gemini_service = GeminiService()
pdf_service = PDFService()
sessions: dict[str, VisitSession] = {}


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
    clear_processing_task: bool = True,
    timestamp_offset: float = 0.0,
) -> None:
    """Process one 5-second window without blocking the ingest loop."""

    started_at = perf_counter()
    try:
        stream_responses = await pipeline.process_audio_segment(
            audio_snapshot,
            input_format=session.input_format,
            timestamp_offset=timestamp_offset,
        )
        for response in stream_responses:
            if not await safe_send_json(websocket, response.model_dump()):
                return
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
            logger.exception("Chunk processing failed", extra={"visit_id": session.visit_id})
            await safe_send_json(
                websocket,
                {"type": "error", "visit_id": session.visit_id, "message": "Background processing failed."},
            )
    finally:
        if clear_processing_task:
            session.processing_task = None
        logger.info(
            "Chunk lifecycle complete",
            extra={"visit_id": session.visit_id, "latency_ms": round((perf_counter() - started_at) * 1000, 2)},
        )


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
            audio_snapshot, timestamp_offset = build_contextual_segment(
                previous_segment=session.previous_segment_bytes,
                current_segment=raw_segment,
                input_format=session.input_format,
            )
            await process_visit_buffer(
                websocket,
                session,
                pipeline,
                audio_snapshot,
                clear_processing_task=False,
                timestamp_offset=timestamp_offset,
            )
            session.previous_segment_bytes = raw_segment
    finally:
        session.processing_task = None


async def flush_buffered_audio(
    websocket: WebSocket,
    session: VisitSession,
    pipeline: ClinicalPipeline,
) -> None:
    """Force-process any buffered audio that has not yet crossed the size threshold."""

    audio_snapshot = await session.audio_buffer.snapshot()
    if not audio_snapshot:
        return
    await session.audio_buffer.reset()
    await process_visit_buffer(websocket, session, pipeline, audio_snapshot)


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
    return True


@app.get("/health")
async def healthcheck() -> dict[str, str]:
    """Readiness probe for orchestration and local smoke tests."""

    return {"status": "ok"}


@app.get("/patients/{patient_id}")
async def get_patient(patient_id: str) -> dict:
    """Return patient metadata for the frontend header and static risk cards."""

    patient = await supabase_service.fetch_patient(patient_id)
    if not patient:
        raise HTTPException(status_code=404, detail="Patient not found")
    return patient


@app.get("/visits/{visit_id}")
async def get_visit(visit_id: str) -> dict:
    """Return one visit with parsed transcript history and summary artifacts."""

    visit = await supabase_service.fetch_visit_details(visit_id)
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")
    return visit


@app.get("/visits/{visit_id}/soap.pdf")
async def get_visit_soap_pdf(visit_id: str) -> Response:
    """Return a downloadable SOAP PDF using current visit and patient metadata."""

    visit = await supabase_service.fetch_visit_details(visit_id)
    if not visit:
        raise HTTPException(status_code=404, detail="Visit not found")

    patient = visit.get("patient") or {}
    pdf_bytes = pdf_service.render_visit_soap_pdf(patient=patient, visit=visit)
    filename = f"visit-{visit_id}-soap.pdf"
    headers = {"Content-Disposition": f'attachment; filename="{filename}"'}
    return Response(content=pdf_bytes, media_type="application/pdf", headers=headers)


@app.websocket("/ws/stream/{visit_id}")
async def stream_audio_websocket(websocket: WebSocket, visit_id: str) -> None:
    """Receive live audio, buffer it, and emit enriched transcript artifacts."""

    await websocket.accept()
    session = sessions.setdefault(visit_id, VisitSession(visit_id=visit_id))
    pipeline = ClinicalPipeline(
        visit_id=visit_id,
        supabase_service=supabase_service,
        gemini_service=gemini_service,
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
                await supabase_service.ensure_visit_exists(visit_id)
                session.visit_bootstrapped = True

            if session.mark_audio_activity(silent=audio_is_silent(chunk, input_format=session.input_format)):
                await safe_send_json(websocket, {"type": "warning", "message": "No audio detected"})

            if session.stream_mode == "segment":
                await session.enqueue_segment(chunk)
                if session.processing_task is None:
                    session.processing_task = asyncio.create_task(
                        process_pending_segments(websocket, session, pipeline)
                    )
                continue

            try:
                await session.audio_buffer.append(chunk)
            except Exception:
                logger.exception("Failed to append audio packet", extra={"visit_id": visit_id})
                await safe_send_json(
                    websocket,
                    {"type": "error", "visit_id": visit_id, "message": "Audio packet could not be buffered."},
                )
                continue

            if session.processing_task is None and await session.audio_buffer.ready_for_processing():
                audio_snapshot = await session.audio_buffer.snapshot()
                await session.audio_buffer.reset()
                session.processing_task = asyncio.create_task(
                    process_visit_buffer(websocket, session, pipeline, audio_snapshot)
                )
    except WebSocketDisconnect:
        logger.info("Client disconnected", extra={"visit_id": visit_id})
        if session.processing_task is not None:
            with suppress(asyncio.CancelledError):
                await session.processing_task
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

