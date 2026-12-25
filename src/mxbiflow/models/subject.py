"""The subjects of a run's configuration."""

from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from .levels import Levels
from .schema import COGMATRIX_MARKER, STAGE_MARKER


class SubjectConfig(BaseModel):
    """Where a subject's next run starts, and its own defaults."""

    model_config = ConfigDict(frozen=True)

    stage: str = Field(default="idle", json_schema_extra={STAGE_MARKER: True})
    progress: Levels | None = Field(
        default=None,
        description="The subject's level in this stage; null in a stage without levels",
    )
    stages: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        description=(
            "Stage name to the fields of its configuration that differ for this "
            "subject, merged over the stage's default"
        ),
    )


class Subject(BaseModel):
    """An animal that takes part; ``id`` is its CogMatrix ID."""

    model_config = ConfigDict(frozen=True)

    id: UUID | None = Field(
        default=None, json_schema_extra={COGMATRIX_MARKER: "subject"}
    )
    name: str = Field(min_length=1, pattern=r"\S")
    # An MXBI animal carries exactly one RFID tag.
    rfid_tag: str = Field(min_length=1, pattern=r"\S")
    config: SubjectConfig = Field(default_factory=SubjectConfig)
