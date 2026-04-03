"""Gemini-backed clinical intelligence service."""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

from dotenv import load_dotenv
from pydantic import ValidationError
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from models.schemas import SoapNote
from utils.logger import get_logger


logger = get_logger("clinical_scribe.gemini")


def _is_rate_limited(error: Exception) -> bool:
    """Detect Gemini rate-limit errors by message content."""

    text = str(error).lower()
    return "429" in text or "rate limit" in text or "resource exhausted" in text


class GeminiService:
    """Generate validated SOAP-note artifacts from transcript and visit context."""

    def __init__(self) -> None:
        load_dotenv()
        self.api_key = os.getenv("GEMINI_API_KEY", "")
        self.model = os.getenv("GEMINI_MODEL", "gemini-1.5-flash")
        self.temperature = float(os.getenv("GEMINI_TEMPERATURE", "0.2"))
        self._model = None

    def _get_model(self):
        """Lazily initialize the requested google-generativeai client."""

        if self._model is None:
            import google.generativeai as genai

            if not self.api_key:
                raise RuntimeError("GEMINI_API_KEY is not configured.")
            genai.configure(api_key=self.api_key)
            self._model = genai.GenerativeModel(self.model)
        return self._model

    @retry(
        reraise=True,
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=16),
        retry=retry_if_exception(_is_rate_limited),
    )
    def _generate_once(self, prompt: str) -> str:
        """Issue one Gemini request and return raw text."""

        model = self._get_model()
        response = model.generate_content(
            prompt,
            generation_config={
                "temperature": self.temperature,
                "response_mime_type": "application/json",
            },
        )
        text = getattr(response, "text", "") or ""
        if not text.strip():
            raise RuntimeError("Gemini returned an empty response.")
        return text

    async def generate_soap_note(
        self,
        visit_id: str,
        transcript_rows: list[dict[str, Any]],
        visit_context: dict[str, Any],
    ) -> SoapNote:
        """Generate and validate a SOAP note with ICD-10 output."""

        transcript_text = "\n".join(
            f"{row.get('speaker', 'Unknown')}: {row.get('text', '')}" for row in transcript_rows
        ).strip()
        if not transcript_text:
            raise ValueError("Cannot generate a SOAP note without transcript content.")

        prompt = self._build_prompt(visit_id, transcript_text, visit_context)
        raw_text = await asyncio.to_thread(self._generate_once, prompt)
        soap_note = self._parse_response(raw_text)
        logger.info(
            "Generated SOAP note",
            extra={"visit_id": visit_id, "model": self.model, "icd10_count": len(soap_note.icd10_codes)},
        )
        return soap_note

    def _build_prompt(self, visit_id: str, transcript_text: str, visit_context: dict[str, Any]) -> str:
        """Construct the finish-time clinical prompt with embedded context."""

        context_json = json.dumps(visit_context, ensure_ascii=True, default=str)
        return (
            "You are a clinical documentation assistant.\n"
            "Return ONLY valid JSON matching this schema:\n"
            "{"
            '"subjective":"string",'
            '"objective":"string",'
            '"assessment":"string",'
            '"plan":"string",'
            '"vitals_string":"string",'
            '"active_medications":["string"],'
            '"icd10_codes":[{"code":"string","description":"string"}]'
            "}\n\n"
            f"Visit ID: {visit_id}\n"
            f"Visit context: {context_json}\n"
            "Transcript:\n"
            f"{transcript_text}\n"
            "\n"
            "Rules:\n"
            "- vitals_string should be a concise one-line summary of any vitals mentioned.\n"
            "- active_medications should list currently relevant medications mentioned in the encounter.\n"
            "- If no vitals or medications are present, return an empty string or empty list.\n"
        )

    def _parse_response(self, raw_text: str) -> SoapNote:
        """Validate Gemini JSON output with Pydantic."""

        cleaned = raw_text.strip()
        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`")
            cleaned = cleaned.replace("json\n", "", 1).strip()

        try:
            return SoapNote.model_validate_json(cleaned)
        except ValidationError as error:
            logger.exception("Gemini response failed schema validation.")
            raise RuntimeError("Gemini returned invalid SOAP JSON.") from error

