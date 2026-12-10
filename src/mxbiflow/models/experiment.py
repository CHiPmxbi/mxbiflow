"""Experiment configuration that operators edit in cogmote (cagelab/cogmote#344).

cogmote generates its form from :func:`experiment_config_schema` and sends the
result to the rig in the device configuration, where mxbiflow reads it with
``pymotego.Client().get_config()``. The subjects are not part of what operators
save: cogmote adds those enrolled on the device in CogMatrix, each with its
settings and current progress (CHiPmxbi/mxbiflow#285, cagelab/cogmote#611).
The schema declares them as ``subjects[].settings`` (:class:`SubjectSettings`)
and ``subjects[].progress`` (:class:`Progress`, marked ``x-cogmote-maintained``),
so cogmote can edit both and knows the experiment records progress.
Fields marked ``readOnly`` are filled by cogmote, not by the operator,
``x-cogmatrix`` marks CogMatrix IDs that cogmote offers pickers for and checks,
``x-mxbi-stages`` marks the stage configurations that cogmote's stage editor
writes (:mod:`mxbiflow.models.stage_config`), ``x-mxbi-stage`` marks fields
that name one of the experiment's registered stages, and ``x-mxbi-subject`` marks
fields that name one of the configuration's subjects.
Every object lists its properties in declaration order in ``x-mxbi-order``, since
stores such as PostgreSQL ``jsonb`` do not keep key order.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .reward import RewardEnum

_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"
STAGE_MARKER = "x-mxbi-stage"
SUBJECT_MARKER = "x-mxbi-subject"
ORDER_MARKER = "x-mxbi-order"
MAINTAINED_MARKER = "x-cogmote-maintained"


class CogMatrixRef(BaseModel):
    """A CogMatrix record the operator picks in cogmote; ``x-cogmatrix`` names its type."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1, description="CogMatrix ID")
    name: str = Field(
        default="",
        description="CogMatrix name; set by cogmote",
        json_schema_extra={"readOnly": True},
    )


class Progress(BaseModel):
    """How far a subject has got: what the scheduler needs to start it.

    An experiment may subclass it to add its own fields, such as stimulus
    parameters an optimizer tunes, and pass the subclass to ``run_experiment``.
    mxbiflow keeps the stage and level; the experiment sets its own fields with
    :meth:`~mxbiflow.models.session.Session.set_progress`. A run from cogmote
    starts from the progress in CogMatrix and records the new one once it
    completes.
    """

    model_config = ConfigDict(frozen=True, title="Progress")

    stage: str = Field(
        min_length=1,
        max_length=200,
        description="Stage the subject trains in; must be registered by the experiment",
        json_schema_extra={STAGE_MARKER: True},
    )
    level: int = Field(default=0, ge=0, description="Level within the stage")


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
        json_schema_extra={"x-cogmatrix": "subject"},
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


class CogMatrixSession(BaseModel):
    """The experiment's declaration that a run from cogmote is recorded in CogMatrix (#290).

    Pass it to ``run_experiment(cogmatrix_session=...)``. It holds only what the
    experiment decides; the protocol, subjects and repository come from the
    cogmote configuration, and whether the camera is recorded from its
    ``recording.record_camera``.
    """

    model_config = ConfigDict(frozen=True)

    title: str | None = Field(
        default=None,
        min_length=1,
        description="Session title; by default the device name and session number",
    )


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
        json_schema_extra={"x-cogmatrix": "protocol"},
    )
    repository: CogMatrixRef = Field(
        title="Data repository",
        description="CogMatrix storage repository for the results",
        json_schema_extra={"x-cogmatrix": "repository"},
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
        json_schema_extra={"x-mxbi-stages": True},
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


def inlined_json_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Return the JSON Schema (2020-12) of ``model``.

    References are inlined, so form generators need no ``$ref`` resolution, and
    every object carries its property order in ``x-mxbi-order``.
    """
    schema = model.model_json_schema()
    defs: dict[str, Any] = schema.pop("$defs", {})
    return {"$schema": _SCHEMA_DIALECT, **_inline_refs(schema, defs)}


def _inline_refs(node: Any, defs: dict[str, Any]) -> Any:
    if isinstance(node, list):
        return [_inline_refs(item, defs) for item in node]
    if not isinstance(node, dict):
        return node
    inlined = {key: _inline_refs(value, defs) for key, value in node.items()}
    properties = inlined.get("properties")
    if isinstance(properties, dict) and inlined.get("type") == "object":
        inlined[ORDER_MARKER] = list(properties)
    discriminator = inlined.get("discriminator")
    if isinstance(discriminator, dict) and "mapping" in discriminator:
        # The mapping points into the removed $defs; the oneOf options remain.
        inlined["discriminator"] = {
            k: v for k, v in discriminator.items() if k != "mapping"
        }
    ref = inlined.pop("$ref", None)
    if ref is None:
        return inlined
    target = _inline_refs(defs[ref.removeprefix("#/$defs/")], defs)
    return {**target, **inlined}
