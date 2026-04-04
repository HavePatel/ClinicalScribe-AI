"""Groq-backed clinical intelligence service for SOAP note generation."""

from __future__ import annotations

import asyncio
import json
import os
from typing import Any

from dotenv import load_dotenv
from groq import Groq
from pydantic import ValidationError
from tenacity import retry, retry_if_exception, stop_after_attempt, wait_exponential

from models.schemas import SoapNote
from utils.logger import get_logger


logger = get_logger("clinical_scribe.groq")


def _is_rate_limited(error: Exception) -> bool:
    """Detect Groq rate-limit errors by message content."""

    text = str(error).lower()
    return "429" in text or "rate limit" in text or "quota" in text


class GroqService:
    """Generate validated SOAP-note artifacts from transcript and visit context using Groq LLM."""

    def __init__(self) -> None:
        load_dotenv()
        self.api_key = os.getenv("GROQ_API_KEY", "")
        self.model = os.getenv("GROQ_LLM_MODEL", "llama-3.3-70b-versatile")
        self.temperature = float(os.getenv("GROQ_LLM_TEMPERATURE", "0.2"))

        if not self.api_key:
            raise RuntimeError("GROQ_API_KEY is not configured.")

        self.client = Groq(api_key=self.api_key)

    def _create_fallback_soap_note(self) -> SoapNote:
        """Create a safe fallback SOAP note for empty transcripts."""
        return SoapNote(
            subjective="No clinical conversation recorded",
            objective="No data available",
            assessment="Insufficient information",
            plan="No plan generated",
            vitals_string="",
            active_medications=[],
            icd10_codes=[]
        )

    @retry(
        reraise=True,
        stop=stop_after_attempt(3),
        wait=wait_exponential(multiplier=1, min=1, max=16),
        retry=retry_if_exception(_is_rate_limited),
    )
    def _generate_once(self, messages: list[dict[str, str]]) -> str:
        """Issue one Groq chat completion request and return raw text."""

        response = self.client.chat.completions.create(
            model=self.model,
            messages=messages,
            temperature=self.temperature,
        )

        text = response.choices[0].message.content or ""
        if not text.strip():
            raise RuntimeError("Groq returned an empty response.")
        return text

    async def generate_soap_note(
        self,
        visit_id: str,
        transcript_rows: list[dict[str, Any]],
        visit_context: dict[str, Any],
    ) -> SoapNote:
        """Generate and validate a SOAP note using Groq LLM."""

        transcript_text = "\n".join(
            f"{row.get('speaker', 'Unknown')}: {row.get('text', '')}" for row in transcript_rows
        ).strip()

        # FIX 1: Handle empty transcript before calling Groq
        if not transcript_text:
            logger.warning("Empty transcript provided, returning safe fallback SOAP note", extra={"visit_id": visit_id})
            return self._create_fallback_soap_note()

        messages = self._build_messages(visit_id, transcript_text, visit_context)
        raw_text = await asyncio.to_thread(self._generate_once, messages)
        soap_note = self._parse_response(raw_text)

        logger.info(
            "Generated SOAP note via Groq",
            extra={"visit_id": visit_id, "model": self.model, "icd10_count": len(soap_note.icd10_codes)},
        )
        return soap_note

    def _build_messages(self, visit_id: str, transcript_text: str, visit_context: dict[str, Any]) -> list[dict[str, str]]:
        """Construct the chat completion messages for Groq."""

        visit_context_json = json.dumps(visit_context, ensure_ascii=True, default=str)

        system_message = {
            "role": "system",
            "content": "You are a highly accurate clinical documentation assistant."
        }

        user_content = f'''Convert the following doctor-patient conversation into a structured SOAP note.

Return ONLY valid JSON.
Do NOT include markdown, explanations, or extra text.
Do NOT wrap output in code blocks.

Schema:

{{
"subjective": "string",
"objective": "string",
"assessment": "string",
"plan": "string",
"vitals_string": "string",
"active_medications": ["string"],
"icd10_codes": [
{{
"code": "string",
"description": "string"
}}
]
}}

Visit ID:
{visit_id}

Visit Context:
{visit_context_json}

Transcript:
{transcript_text}

STRICT RULES:

* You MUST provide meaningful content for ALL fields - never leave them empty
* If transcript is unclear or minimal, provide reasonable clinical placeholders
* subjective: Always describe what the patient reported (use "Patient reports..." if needed)
* objective: Always describe clinical findings (use "No physical exam documented" if needed)
* assessment: Always provide clinical impression (use "Further evaluation needed" if unclear)
* plan: Always provide next steps (use "Follow up as indicated" if unclear)
* vitals_string: Use "Not documented" if no vitals mentioned
* active_medications: Use [] if no medications mentioned
* icd10_codes: Use [] if no clear diagnoses, or provide reasonable codes based on context

CRITICAL: Return ONLY JSON. No explanation. No empty strings allowed.'''

        user_message = {
            "role": "user",
            "content": user_content
        }

        return [system_message, user_message]

    def _parse_response(self, raw_text: str) -> SoapNote:
        """Parse and validate Groq's JSON response into a SoapNote object."""

        cleaned = raw_text.strip()

        # Handle cases where model returns markdown-wrapped JSON
        if cleaned.startswith("```"):
            cleaned = cleaned.strip("`")
            cleaned = cleaned.replace("json\n", "", 1).strip()

        try:
            return SoapNote.model_validate_json(cleaned)
        except ValidationError as error:
            logger.exception("Groq response failed schema validation, using fallback")
            # FIX 4: Return safe fallback instead of crashing
            return self._create_fallback_soap_note()