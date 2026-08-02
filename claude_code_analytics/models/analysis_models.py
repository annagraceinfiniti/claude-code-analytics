"""Pydantic models for analysis functionality."""

from datetime import datetime
from enum import Enum

from pydantic import BaseModel, Field


class AnalysisType(str, Enum):
    """Available analysis types."""

    DECISIONS = "decisions"
    ERRORS = "errors"
    AGENT_USAGE = "agent_usage"
    CUSTOM = "custom"
    # A type needs BOTH a prompt file with a metadata.yaml entry AND a member
    # here. The dropdown is built from metadata.yaml, so adding only a prompt
    # makes the type appear in the UI and then fail validation with a 422 the
    # moment it is chosen.
    FORGOTTEN = "forgotten"
    LEARNING = "learning"
    FUNNY = "funny"
    PSYCHOLOGY = "psychology"
    ASKED_VS_DONE = "asked_vs_done"
    # Future types can be added here
    # PII = "pii"


class AnalysisTypeMetadata(BaseModel):
    """Metadata for an analysis type."""

    name: str = Field(..., description="Display name")
    description: str = Field(..., description="Short description")
    file: str = Field(..., description="Jinja2 template file")


class AnalysisResult(BaseModel):
    """Result of running an analysis."""

    session_id: str
    analysis_type: AnalysisType
    result_text: str = Field(..., description="Markdown analysis output")
    created_at: datetime = Field(default_factory=datetime.now)

    # Optional metadata
    input_tokens: int | None = None
    output_tokens: int | None = None
    model_name: str | None = None
