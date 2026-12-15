from copy import deepcopy
from datetime import UTC, datetime
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    SerializeAsAny,
    computed_field,
    field_serializer,
)

type ContextMap = dict[str, SerializeAsAny[BaseModel]]


def validate_context_key(key: str) -> None:
    if not key.strip():
        raise ValueError("context key must not be empty")


class ContextState(BaseModel):
    # Kept for the run only and left out of the session snapshot: experiments
    # keep trial records here, which grew the snapshot with every trial (#327).
    contexts: ContextMap = Field(default_factory=dict, exclude=True)

    def get_context[T: BaseModel](self, key: str, context_type: type[T]) -> T | None:
        validate_context_key(key)
        context = self.contexts.get(key)
        if context is None:
            return None
        if not isinstance(context, context_type):
            raise TypeError(
                f"Expected {context_type.__name__}, got {type(context).__name__}"
            )
        return context


class AnimalConfig(BaseModel):
    model_config = ConfigDict(frozen=True)

    # An MXBI animal carries exactly one RFID tag (#300).
    rfid_tag: str = Field(min_length=1)
    name: str = "mock"
    stage: str = "idle"
    level: int = Field(default=0, ge=0)
    # Ordered stage names for manual next/prev navigation; empty disables it.
    stage_order: tuple[str, ...] = ()
    # The animal's own defaults (#307): stage name to the fields of that
    # stage's configuration that differ from the stage's default.
    stages: dict[str, dict[str, Any]] = Field(default_factory=dict)

    def with_start(
        self, *, stage: str, level: int, stages: dict[str, dict[str, Any]]
    ) -> AnimalConfig:
        """The configuration the animal's next run starts from."""
        return self.model_validate(
            {**self.model_dump(), "stage": stage, "level": level, "stages": stages}
        )


class AnimalBaseInfo(BaseModel):
    animal: str
    trial_id: int
    level: int
    level_trial_id: int
    animal_session_id: int
    animal_session_trial_id: int


class StageState(ContextState):
    stage_name: str
    stage_trial_id: int = Field(default=0, ge=0)

    initial_level: int = Field(default=0, ge=0)
    level: int = Field(default=0, ge=0)
    level_trial_id: int = Field(default=0, ge=0)


class StageSnapshot(ContextState):
    model_config = ConfigDict(frozen=True)

    stage_name: str
    stage_trial_id: int = Field(ge=0)
    initial_level: int = Field(ge=0)
    level: int = Field(ge=0)
    level_trial_id: int = Field(ge=0)

    @classmethod
    def from_state(cls, state: StageState) -> StageSnapshot:
        return cls(
            contexts=deepcopy(state.contexts),
            stage_name=state.stage_name,
            stage_trial_id=state.stage_trial_id,
            initial_level=state.initial_level,
            level=state.level,
            level_trial_id=state.level_trial_id,
        )


class AnimalSessionState(BaseModel):
    session_id: int = Field(ge=0)
    start_at: datetime = Field(default_factory=lambda: datetime.now(UTC))
    end_at: datetime | None = None
    trial_id: int = Field(default=0, ge=0)

    @field_serializer("start_at", "end_at", when_used="json")
    def _serialize_timestamp(self, value: datetime | None) -> str | None:
        if value is None:
            return None
        return value.astimezone().isoformat(timespec="microseconds")


class Animal(ContextState):
    config: AnimalConfig = Field(frozen=True, exclude=True)

    trial_id: int = Field(default=0, ge=0)
    current_stage_name: str = "idle"
    stages: dict[str, StageState] = Field(default_factory=dict)
    # The animal's own defaults now: its config's, as set_stage_config changes
    # them (#307).
    own_defaults: dict[str, dict[str, Any]] = Field(default_factory=dict)
    initial_stage: StageSnapshot | None = None
    final_stage: StageSnapshot | None = None
    current_animal_session: AnimalSessionState | None = None
    animal_sessions: list[AnimalSessionState] = Field(default_factory=list)

    @computed_field
    @property
    def rfid_tag(self) -> str:
        return self.config.rfid_tag

    @computed_field
    @property
    def name(self) -> str:
        return self.config.name

    @property
    def current_stage(self) -> StageState:
        state = self.stages.get(self.current_stage_name)
        if state is None:
            raise ValueError(f"Unknown stage: {self.current_stage_name}")
        return state

    @property
    def base_info(self) -> AnimalBaseInfo:
        current_session = self.current_animal_session
        if current_session is None:
            raise ValueError("Animal session is not started")

        return AnimalBaseInfo(
            animal=self.config.name,
            trial_id=self.trial_id,
            level=self.current_stage.level,
            level_trial_id=self.current_stage.level_trial_id,
            animal_session_id=current_session.session_id,
            animal_session_trial_id=current_session.trial_id,
        )
