"""Typed schemas for stream responses and SOAP generation."""

from __future__ import annotations

from enum import Enum
from typing import Literal

from pydantic import BaseModel, Field


class EntityType(str, Enum):
    """Supported lightweight medical NER labels."""

    MEDICATION = "MEDICATION"
    SYMPTOM = "SYMPTOM"
    CONDITION = "CONDITION"


class MedicalEntity(BaseModel):
    """A tagged entity extracted from transcript text."""

    text: str = Field(min_length=1)
    type: EntityType


class StreamResponse(BaseModel):
    """Artifact-style stream payload sent back to the frontend."""

    visit_id: str
    speaker: Literal["Doctor", "Patient", "Unknown"]
    text: str = Field(min_length=1)
    timestamp: float = Field(ge=0)
    entities: list[MedicalEntity] = Field(default_factory=list)
    confidence: float = Field(default=1.0, ge=0.0, le=1.0)
    is_final: bool = True


class ICD10Code(BaseModel):
    """Structured ICD-10 label emitted during SOAP generation."""

    code: str = Field(min_length=1)
    description: str = Field(min_length=1)


class SoapNote(BaseModel):
    """Validated SOAP note output from Groq."""

    subjective: str = Field(default="No clinical conversation recorded")
    objective: str = Field(default="No data available")
    assessment: str = Field(default="Insufficient information")
    plan: str = Field(default="No plan generated")
    vitals_string: str = ""
    active_medications: list[str] = Field(default_factory=list)
    icd10_codes: list[ICD10Code] = Field(default_factory=list)


class FinishSignal(BaseModel):
    """Supported finalization signal formats."""

    action: Literal["FINISH"] | None = None
    type: Literal["FINISH_VISIT"] | None = None
