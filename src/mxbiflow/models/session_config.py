from typing import Any
from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field, model_validator

from .reward import RewardEnum
from .schema import STAGE_MARKER, SUBJECT_MARKER
from .stage_config import DEFAULT_KEY
from .subject import Subject

# Above what any screen shows; the panel's field ends here too.
MAX_FPS_LIMIT = 1000


class CogMatrixConfig(BaseModel):
    model_config = ConfigDict(frozen=True)
    enabled: bool = Field(default=False, strict=True)
    project_id: UUID | None = None
    protocol_id: UUID | None = None
    repository_id: UUID | None = None


class SessionConfig(BaseModel):
    """What a run does, the ``session`` of a ``Configuration``.

    It is all the game loop needs. An editor can offer a picker for the fields that
    carry a marker of ``mxbiflow.models.schema``.
    """

    model_config = ConfigDict(frozen=True)

    enable_audio: bool = Field(default=False, strict=True)
    record_video: bool = Field(default=False, strict=True)
    send_report: bool = Field(default=False, strict=True)
    cogmatrix: CogMatrixConfig = CogMatrixConfig()
    experimenter: str = "auto"
    reward_type: RewardEnum = RewardEnum.AGUM_ONE_FIFTH
    note: str = Field(default="", max_length=1000)

    default_scene: str | None = Field(
        default=None,
        min_length=1,
        description="Scene shown when no subject is present; absent uses idle",
        json_schema_extra={STAGE_MARKER: True},
    )
    unknown_animal_as: str | None = Field(
        default=None,
        min_length=1,
        description=(
            "Subject that runs when the RFID read fails or the tag is not configured; "
            "its trials are recorded under this subject"
        ),
        json_schema_extra={SUBJECT_MARKER: True},
    )
    fault_fallback: str | None = Field(
        default=None,
        min_length=1,
        description="Scene shown after a failure, until the run is stopped; absent is a black screen",
        json_schema_extra={STAGE_MARKER: True},
    )
    stage_order: tuple[str, ...] = Field(
        default=(),
        description="Stages in the order of the next and previous stage commands; empty disables them",
    )

    hide_cursor: bool = True
    fullscreen: bool = True
    max_fps: int = Field(
        default=30,
        ge=1,
        le=MAX_FPS_LIMIT,
        title="Max FPS",
        description="The game loop runs at most this many frames per second",
    )

    subjects: tuple[Subject, ...] = ()
    stage_configs: dict[str, dict[str, Any]] = Field(
        default_factory=dict,
        description=(
            "Stage name to its configuration; a stage without one uses the default "
            "in its config.json"
        ),
    )

    @model_validator(mode="after")
    def _validate_subjects(self) -> SessionConfig:
        if not self.subjects:
            if self.unknown_animal_as:
                raise ValueError(
                    f"unknown_animal_as {self.unknown_animal_as!r} is not a subject: "
                    "there are none"
                )
            return self
        for label, values in (
            ("names", [subject.name for subject in self.subjects]),
            ("RFID tags", [subject.rfid_tag for subject in self.subjects]),
            ("IDs", [str(subject.id) for subject in self.subjects if subject.id]),
        ):
            repeated = sorted({value for value in values if values.count(value) > 1})
            if repeated:
                raise ValueError(
                    f"subject {label} must be unique, repeated: {', '.join(repeated)}"
                )
        if not self.unknown_animal_as:
            raise ValueError(
                "unknown_animal_as must be set when subjects are configured"
            )
        names = [subject.name for subject in self.subjects]
        if DEFAULT_KEY in names:
            # A stage's configuration document has the animals next to this key.
            raise ValueError(f"a subject cannot be named {DEFAULT_KEY!r}")
        if self.unknown_animal_as not in names:
            raise ValueError(
                f"unknown_animal_as {self.unknown_animal_as!r} is not one of the "
                f"subjects: {', '.join(names)}"
            )
        return self
