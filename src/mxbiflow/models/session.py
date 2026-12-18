import json
from collections.abc import Mapping
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field, field_serializer

from ..errors import RunRefused
from ..utils.atomic_write import atomic_write
from .animal import (
    Animal,
    AnimalSessionState,
    ContextState,
    StageSnapshot,
    StageState,
    validate_context_key,
)
from .session_config import SessionConfig
from .session_counter import SessionCounter
from .stage_config import LEVELS_KEY, StageDefinition, overrides_of
from .subject import Subject, SubjectConfig


class SessionState(ContextState):
    session_id: int = Field(default=0, ge=0)
    start_at: datetime | None = None
    end_at: datetime | None = None
    data_path: Path | None = None
    current_scene: str | None = None
    current_animal_name: str | None = None
    animals: dict[str, Animal] = Field(default_factory=dict)

    @field_serializer("start_at", "end_at", when_used="json")
    def _serialize_timestamp(self, value: datetime | None) -> str | None:
        if value is None:
            return None
        return value.astimezone().isoformat(timespec="microseconds")


class Session:
    """One run's state: its number, its data directory and its animals.

    Every change is written to the snapshot in the data directory once the session has
    started.
    """

    def __init__(
        self,
        config: SessionConfig,
        *,
        stages: Mapping[str, StageDefinition],
        counter: SessionCounter,
        data_root: Path,
    ) -> None:
        """``stages`` are the stages with a configuration model, by stage name."""
        self._config = config
        self._stages = stages
        self._counter = counter
        self._data_root = data_root.resolve()
        self.state = SessionState(
            animals={subject.name: _animal(subject) for subject in config.subjects}
        )

    @property
    def config(self) -> SessionConfig:
        return self._config

    @property
    def session_id(self) -> int:
        return self.state.session_id

    @property
    def start_at(self) -> datetime | None:
        return self.state.start_at

    @property
    def end_at(self) -> datetime | None:
        return self.state.end_at

    @property
    def current_scene(self) -> str | None:
        return self.state.current_scene

    @property
    def animals(self) -> Mapping[str, Animal]:
        return self.state.animals

    @property
    def current_animal(self) -> Animal | None:
        key = self.state.current_animal_name
        if key is None:
            return None
        return self.state.animals[key]

    def require_current_animal(self) -> Animal:
        animal = self.current_animal
        if animal is None:
            raise RuntimeError(
                "Animal is not set. Please call set_current_animal() first"
            )
        return animal

    @property
    def data_root(self) -> Path:
        return self._data_root

    @property
    def data_path(self) -> Path:
        """The run's data directory, in the data root: its date and its number.

        Raises ``RuntimeError`` before the start, as every path below does.
        """
        if self.state.data_path is None:
            raise RuntimeError("Session is not started")
        return self.state.data_path

    @property
    def absolute_data_path(self) -> Path:
        return self._data_root / self.data_path

    def animal_data_path(self, animal: str) -> Path:
        if animal not in self.state.animals:
            raise ValueError(f"animal {animal} not found")
        return Path(animal) / self.data_path

    def absolute_animal_data_path(self, animal: str) -> Path:
        return self._data_root / self.animal_data_path(animal)

    @property
    def screenshot_data_path(self) -> Path:
        return Path("screenshot") / self.data_path

    @property
    def absolute_screenshot_data_path(self) -> Path:
        return self._data_root / self.screenshot_data_path

    @property
    def snapshot_path(self) -> Path:
        """The session's snapshot, kept current during the run."""
        return self.data_path / "session.json"

    def snapshot(self) -> dict[str, object]:
        return {
            "config": self._config.model_dump(mode="json"),
            "state": self.state.model_dump(mode="json"),
        }

    def checkpoint(self) -> None:
        """Write the snapshot; does nothing before the start."""
        if self.state.start_at is None:
            return
        atomic_write(
            self._data_root / self.snapshot_path,
            json.dumps(self.snapshot(), ensure_ascii=False, indent=2),
        )

    def start(self) -> None:
        """Give the run its number and its place under the data root.

        Raises :class:`~mxbiflow.errors.RunRefused` when an earlier run has the same
        date and number.
        """
        if self.state.start_at is not None:
            raise RuntimeError("Session is already started")

        number = self._counter.next()
        start_at = datetime.now(UTC)
        data_path = Path(start_at.strftime("%Y%m%d")) / str(number)
        # An animal's data is in <root>/<animal>/<data path>, the run's in <root>/<data path>.
        root = self._data_root
        taken = next(
            (p for p in (root / data_path, *root.glob(f"*/{data_path}")) if p.exists()),
            None,
        )
        if taken is not None:
            raise RunRefused(
                f"session {data_path} already has data in {taken}; "
                "start again to take the next number"
            )
        self.state.session_id = number
        self.state.start_at = start_at
        self.state.data_path = data_path
        self.checkpoint()

    def end(self) -> None:
        if self.state.start_at is None:
            raise RuntimeError("Session is not started")
        if self.state.end_at is not None:
            return

        animal = self.current_animal
        if animal is not None:
            self._end_animal_session(animal)
            self.state.current_animal_name = None
        self.state.end_at = datetime.now(UTC)
        self.checkpoint()

    def set_stage_config(
        self,
        new_config: BaseModel,
        *,
        animal: str | None = None,
        stage: str | None = None,
    ) -> None:
        """Change the animal's configuration of the stage, the current ones by default.

        The animal keeps the fields of ``new_config`` that differ from the stage default
        as its own defaults for the stage. Raises ``ValueError`` for a stage without a
        configuration model or values that do not fit it, and ``TypeError`` unless
        ``new_config`` is an instance of the stage's model.
        """
        state = self._resolve_animal(animal)
        name = state.current_stage_name if stage is None else stage
        definition = self._stages.get(name)
        if definition is None:
            raise ValueError(f"stage {name} has no configuration model")
        if not isinstance(new_config, definition.model):
            raise TypeError(
                f"expected {definition.model.__name__} for stage {name}, "
                f"got {type(new_config).__name__}"
            )
        default = definition.model.model_validate(definition.default()).model_dump(
            mode="json", exclude_computed_fields=True
        )
        # `model_copy` does not validate, and the next run refuses what does not fit.
        values = new_config.model_dump(mode="json", exclude_computed_fields=True)
        definition.model.model_validate(values, extra="forbid")
        overrides = overrides_of(values, default)
        if overrides:
            state.own_defaults[name] = overrides
        else:
            state.own_defaults.pop(name, None)
        self.checkpoint()

    def stage_config_document(self, name: str) -> dict[str, Any]:
        """The animals' own defaults for stage ``name``, by animal name."""
        return {
            animal.name: animal.own_defaults[name]
            for animal in self.state.animals.values()
            if name in animal.own_defaults
        }

    def subjects(self) -> tuple[Subject, ...]:
        """Each subject with its configuration now: the one its next run starts from."""
        return tuple(
            animal.subject.model_copy(
                update={
                    "config": SubjectConfig(
                        stage=animal.current_stage_name,
                        level=animal.current_stage.level,
                        stages=dict(animal.own_defaults),
                    )
                }
            )
            for animal in self.state.animals.values()
        )

    def set_current_scene(self, scene: str | None) -> None:
        if self.state.current_scene == scene:
            return
        self.state.current_scene = scene
        self.checkpoint()

    def clear_current_animal(self) -> None:
        animal = self.current_animal
        if animal is None:
            return

        self._end_animal_session(animal)
        self.state.current_animal_name = None
        self.checkpoint()

    def set_current_animal(self, animal: str) -> None:
        try:
            next_animal = self.state.animals[animal]
        except KeyError as error:
            raise ValueError(f"animal {animal} not found") from error

        current = self.current_animal
        if (
            next_animal is not current
            and next_animal.current_animal_session is not None
        ):
            raise ValueError(f"animal {animal} session is already started")
        if current is not None:
            self._end_animal_session(current)

        self.state.current_animal_name = animal
        self._start_animal_session(next_animal)
        self.checkpoint()

    def set_current_stage(self, stage: StageState | str) -> None:
        animal = self.require_current_animal()
        if isinstance(stage, str):
            stage = StageState(stage_name=stage, level=self._first_level(stage))

        animal.current_stage_name = stage.stage_name
        animal.stages.setdefault(stage.stage_name, stage)
        self.checkpoint()

    def _first_level(self, stage: str) -> int:
        """Where an animal starts in a stage it was not in: level 1, 0 without levels."""
        definition = self._stages.get(stage)
        return int(definition is not None and LEVELS_KEY in definition.default())

    @property
    def next_stage(self) -> str | None:
        """Return the next stage name for the current animal, if any."""
        return self._adjacent_stage(1)

    @property
    def prev_stage(self) -> str | None:
        """Return the previous stage name for the current animal, if any."""
        return self._adjacent_stage(-1)

    def go_next_stage(self) -> str | None:
        """Move the current animal to the next configured stage, if any."""
        return self._go_to_adjacent_stage(1)

    def go_prev_stage(self) -> str | None:
        """Move the current animal to the previous configured stage, if any."""
        return self._go_to_adjacent_stage(-1)

    def _adjacent_stage(self, delta: int) -> str | None:
        animal = self.current_animal
        if animal is None:
            return None

        stage_order = self._config.stage_order
        if not stage_order:
            return None
        try:
            index = stage_order.index(animal.current_stage_name)
        except ValueError:
            return None

        target_index = index + delta
        if target_index < 0 or target_index >= len(stage_order):
            return None
        return stage_order[target_index]

    def _go_to_adjacent_stage(self, delta: int) -> str | None:
        target = self._adjacent_stage(delta)
        if target is None:
            return None
        self.set_current_stage(target)
        return target

    def add_trial(self) -> None:
        animal = self.require_current_animal()
        animal_session = animal.current_animal_session
        if animal_session is None:
            raise RuntimeError("Animal session is not started")
        stage = animal.current_stage

        animal.trial_id += 1
        stage.stage_trial_id += 1
        stage.level_trial_id += 1
        animal_session.trial_id += 1
        self.checkpoint()

    def level_up(
        self,
        *,
        animal: str | None = None,
        stage: str | None = None,
    ) -> int:
        stage_state = self._resolve_stage(animal=animal, stage=stage)
        stage_state.level_trial_id = 0
        stage_state.level += 1
        self.checkpoint()
        return stage_state.level

    def level_down(
        self,
        *,
        animal: str | None = None,
        stage: str | None = None,
    ) -> int:
        stage_state = self._resolve_stage(animal=animal, stage=stage)
        if stage_state.level == 0:
            raise ValueError("level cannot be less than 0")

        stage_state.level_trial_id = 0
        stage_state.level -= 1
        self.checkpoint()
        return stage_state.level

    def get_context[T: BaseModel](self, key: str, context_type: type[T]) -> T | None:
        return self.state.get_context(key, context_type)

    def set_context(self, key: str, context: BaseModel) -> None:
        validate_context_key(key)
        self.state.contexts[key] = context

    def _resolve_animal(self, animal: str | None) -> Animal:
        if animal is None:
            return self.require_current_animal()
        try:
            return self.state.animals[animal]
        except KeyError as error:
            raise ValueError(f"animal {animal} not found") from error

    def set_animal_context(
        self,
        key: str,
        context: BaseModel,
        *,
        animal: str | None = None,
    ) -> None:
        validate_context_key(key)
        self._resolve_animal(animal).contexts[key] = context

    def set_stage_context(
        self,
        key: str,
        context: BaseModel,
        *,
        animal: str | None = None,
        stage: str | None = None,
    ) -> None:
        stage_state = self._resolve_stage(animal=animal, stage=stage)
        validate_context_key(key)
        stage_state.contexts[key] = context

    def _start_animal_session(self, animal: Animal) -> None:
        if animal.current_animal_session is not None:
            raise ValueError("Animal session is already started")

        if animal.initial_stage is None:
            animal.initial_stage = StageSnapshot.from_state(animal.current_stage)
        animal.final_stage = None

        animal_session = AnimalSessionState(session_id=len(animal.animal_sessions) + 1)
        animal.current_animal_session = animal_session
        animal.animal_sessions.append(animal_session)

    def _end_animal_session(self, animal: Animal) -> None:
        animal_session = animal.current_animal_session
        if animal_session is None:
            raise ValueError("Animal session is not started")

        animal_session.end_at = datetime.now(UTC)
        animal.current_animal_session = None
        animal.final_stage = StageSnapshot.from_state(animal.current_stage)

    def _resolve_stage(
        self,
        *,
        animal: str | None,
        stage: str | None,
    ) -> StageState:
        animal_state = self._resolve_animal(animal)
        if stage is None:
            return animal_state.current_stage
        try:
            return animal_state.stages[stage]
        except KeyError as error:
            raise ValueError(f"stage {stage} not found") from error


def _animal(subject: Subject) -> Animal:
    """``subject`` in the stage and at the level its configuration starts from."""
    stage = StageState(
        stage_name=subject.config.stage,
        initial_level=subject.config.level,
        level=subject.config.level,
    )
    return Animal(
        subject=subject,
        current_stage_name=stage.stage_name,
        stages={stage.stage_name: stage},
        own_defaults=dict(subject.config.stages),
    )
