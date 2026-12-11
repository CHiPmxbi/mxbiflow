"""Experiment configuration that operators edit in cogmote (cagelab/cogmote#344).

cogmote generates its form from :func:`experiment_config_schema` and sends the
result to the rig in the device configuration, where mxbiflow reads it with
``pymotego.Client().get_config()``. The subjects are not part of what operators
save: cogmote adds those enrolled on the device in CogMatrix, each with its
settings and current progress (CHiPmxbi/mxbiflow#285, cagelab/cogmote#611).
The schema declares them as ``subjects[].settings`` (:class:`SubjectSettings`)
and ``subjects[].progress`` (:class:`~mxbiflow.models.progress.Progress`,
marked ``x-cogmote-maintained``), so cogmote can edit both and knows the
experiment records progress. :mod:`mxbiflow.cogsoma.dto.schema` describes the
``x-`` keywords.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from ...models.progress import Progress
from ...models.reward import RewardEnum
from .schema import (
    COGMATRIX_MARKER,
    MAINTAINED_MARKER,
    STAGE_MARKER,
    STAGES_MARKER,
    SUBJECT_MARKER,
    inlined_json_schema,
)


class CogMatrixRef(BaseModel):
    """A CogMatrix record the operator picks in cogmote; ``x-cogmatrix`` names its type."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1, description="CogMatrix ID")
    name: str = Field(
        default="",
        description="CogMatrix name; set by cogmote",
        json_schema_extra={"readOnly": True},
    )


class SubjectSettings(BaseModel):
    """A subject's own settings, kept with its enrollment in CogMatrix."""

    model_config = ConfigDict(frozen=True, title="Settings")

    stages: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        title="Stage overrides",
        description=(
            "Stage name to the fields of its configuration that differ for this "
            "subject, merged over the stage's default"
        ),
    )


class ExperimentSubject(BaseModel):
    """A subject enrolled on the device, as cogmote sends it; operators edit it in cogmote."""

    model_config = ConfigDict(frozen=True, title="Subject")

    id: str = Field(
        min_length=1,
        title="Subject",
        description="CogMatrix subject ID",
        json_schema_extra={COGMATRIX_MARKER: "subject"},
    )
    name: str = Field(
        default="",
        description="CogMatrix display name; set by cogmote",
        json_schema_extra={"readOnly": True},
    )
    rfid_tags: tuple[str, ...] = Field(
        default=(),
        title="RFID tags",
        description="Current CogMatrix rfid identifiers; set by cogmote",
        json_schema_extra={"readOnly": True},
    )
    settings: SubjectSettings = Field(default_factory=SubjectSettings)
    progress: dict[str, Any] | None = Field(
        default=None,
        description=(
            "Current progress in CogMatrix; null when the protocol does not track "
            "progress. Validated against the experiment's progress model."
        ),
    )


class ExperimentParameters(BaseModel):
    model_config = ConfigDict(frozen=True, title="Parameters")

    reward_type: RewardEnum = Field(
        default=RewardEnum.AGUM_ONE_FIFTH, title="Reward type"
    )
    default_scene: str = Field(
        default="",
        max_length=200,
        title="Default scene",
        description="Scene shown when no subject is present; empty uses idle",
        json_schema_extra={STAGE_MARKER: True},
    )
    fault_fallback: str = Field(
        default="",
        max_length=200,
        title="Fault fallback",
        description="Scene shown on a detector fault; empty uses idle",
        json_schema_extra={STAGE_MARKER: True},
    )
    unknown_animal_as: str = Field(
        min_length=1,
        max_length=200,
        title="Unknown animal as",
        description=(
            "Subject that runs when the RFID read fails or the tag is not configured; "
            "its trials are recorded under this subject"
        ),
        json_schema_extra={SUBJECT_MARKER: True},
    )
    fullscreen: bool = True
    hide_cursor: bool = Field(default=True, title="Hide cursor")
    send_email: bool = Field(
        default=False, title="Send email", description="Send the daily report"
    )
    note: str = Field(default="", max_length=1000)


class RecordingConfig(BaseModel):
    model_config = ConfigDict(frozen=True, title="Recording")

    record_camera: bool = Field(
        default=False,
        title="Record the camera",
        description="Record the rig camera during sessions and upload it to CogMatrix",
    )
    capture_latency_ms: int = Field(
        default=0,
        ge=0,
        le=1000,
        title="Capture latency (ms)",
        description="Camera-to-MediaMTX delay that the trial subtitles correct for",
    )


class ExperimentConfig(BaseModel):
    model_config = ConfigDict(frozen=True, title="MXBI experiment")

    experiment_name: str = Field(
        default="",
        max_length=200,
        description="Experiment name for operators; the rig runs its installed experiment",
    )
    protocol: CogMatrixRef = Field(
        title="Protocol",
        description="CogMatrix protocol of the sessions",
        json_schema_extra={COGMATRIX_MARKER: "protocol"},
    )
    repository: CogMatrixRef = Field(
        title="Data repository",
        description="CogMatrix storage repository for the results",
        json_schema_extra={COGMATRIX_MARKER: "repository"},
    )
    subjects: tuple[ExperimentSubject, ...] = Field(
        min_length=1,
        description=(
            "The subjects enrolled on the device on this protocol; set by cogmote, "
            "fixed for the run"
        ),
        json_schema_extra={"readOnly": True},
    )
    parameters: ExperimentParameters
    recording: RecordingConfig = Field(default_factory=RecordingConfig)
    stages: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        title="Stage configurations",
        description=(
            "Stage name to its config.json document, of which a run from cogmote "
            "uses the default; a stage without one uses its template"
        ),
        json_schema_extra={STAGES_MARKER: True},
    )

    @model_validator(mode="after")
    def _validate_unique_subjects(self) -> ExperimentConfig:
        ids = [subject.id for subject in self.subjects]
        if len(ids) != len(set(ids)):
            raise ValueError("subject IDs must be unique")
        return self


def experiment_config_schema(progress: type[Progress] = Progress) -> dict[str, Any]:
    """Return the JSON Schema (2020-12) of :class:`ExperimentConfig`.

    A subject's ``progress`` is the schema of ``progress``, the experiment's
    progress model, marked ``x-cogmote-maintained``.
    """
    schema = inlined_json_schema(ExperimentConfig)
    subject = schema["properties"]["subjects"]["items"]["properties"]
    progress_schema = inlined_json_schema(progress)
    del progress_schema["$schema"]
    subject["progress"] = {**progress_schema, MAINTAINED_MARKER: True}
    return schema
