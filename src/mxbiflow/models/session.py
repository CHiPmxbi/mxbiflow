import json
import os
import tempfile
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from pydantic import (
    BaseModel,
    ConfigDict,
    Field,
    PrivateAttr,
    ValidationError,
    field_serializer,
    model_validator,
)

from mxbiflow.driver import MXBIModel

from ..cogsoma.dto.schema import COGMATRIX_MARKER, STAGE_MARKER, SUBJECT_MARKER
from .animal import (
    Animal,
    AnimalSessionState,
    ContextState,
    StageSnapshot,
    StageState,
    validate_context_key,
)
from .reward import RewardEnum
from .stage_config import DEFAULT_KEY, LEVELS_KEY, StageDefinition, overrides_of
from .subject import Subject, SubjectConfig


class RecordRef(BaseModel):
    """A record a run belongs to; ``id`` is its CogMatrix ID, absent without CogMatrix."""

    model_config = ConfigDict(frozen=True)

    id: str | None = Field(default=None, min_length=1)
    name: str = ""


class SessionConfig(BaseModel):
    """What a run does, the ``session`` of a :class:`~mxbiflow.core.configuration.Configuration`.

    cogmote shows a picker for the fields that carry a marker of
    :mod:`mxbiflow.cogsoma.dto.schema` and JSON for the rest.
    """

    model_config = ConfigDict(frozen=True)

    experimenter: str = "auto"
    protocol: RecordRef | None = Field(
        default=None, json_schema_extra={COGMATRIX_MARKER: "protocol"}
    )
    # TODO: find a better place for the repository; only the CogMatrix upload uses it.
    repository: RecordRef | None = Field(
        default=None, json_schema_extra={COGMATRIX_MARKER: "repository"}
    )
    reward_type: RewardEnum = RewardEnum.AGUM_ONE_FIFTH
    send_email: bool = Field(default=False, description="Send the session report")
    note: str = Field(default="", max_length=1000)

    default_scene: str = Field(
        default="",
        description="Scene shown when no subject is present; empty uses idle",
        json_schema_extra={STAGE_MARKER: True},
    )
    unknown_animal_as: str = Field(
        default="",
        description=(
            "Subject that runs when the RFID read fails or the tag is not configured; "
            "its trials are recorded under this subject"
        ),
        json_schema_extra={SUBJECT_MARKER: True},
    )
    fault_fallback: str = Field(
        default="",
        description="Scene shown on a detector fault; empty uses idle",
        json_schema_extra={STAGE_MARKER: True},
    )
    stage_order: tuple[str, ...] = Field(
        default=(),
        description="Stages in the order of the next and previous stage commands; empty disables them",
    )

    hide_cursor: bool = True
    fullscreen: bool = True

    record_camera: bool = Field(
        default=False, description="Record the rig camera; only in a run from cogmote"
    )
    capture_latency_ms: int = Field(
        default=0,
        ge=0,
        le=1000,
        description="Camera-to-MediaMTX delay that the trial subtitles correct for",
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
            ("IDs", [subject.id for subject in self.subjects if subject.id]),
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


def upload_name(path: Path, data_root: Path, data_path: Path) -> str:
    """The asset name of a file of the run ``data_path``: its path within the run.

    Files are under ``<data root>/<data path>/`` or ``<data root>/<animal>/<data path>/``,
    and the session already fixes the date and number in the data path, so they are
    left out: ``<animal>/<stage>/<file>``, with ``/`` on every system. Raises
    ``ValueError`` for a file outside the run's data directory.
    """
    parts = path.relative_to(data_root).parts if path.is_relative_to(data_root) else ()
    run = data_path.parts
    for start in (0, 1):
        end = start + len(run)
        if parts[start:end] == run and len(parts) > end:
            return "/".join(parts[:start] + parts[end:])
    raise ValueError(f"{path} is outside the run's data directory")


class SessionState(ContextState):
    session_id: int = Field(default=0, ge=0)
    start_at: datetime | None = None
    end_at: datetime | None = None
    data_path: Path | None = None
    current_scene: str | None = None
    current_animal_name: str | None = None
    animals: dict[str, Animal] = Field(default_factory=dict)
    stage_data_paths: dict[str, dict[str, Path]] = Field(default_factory=dict)

    @field_serializer("start_at", "end_at", when_used="json")
    def _serialize_timestamp(self, value: datetime | None) -> str | None:
        if value is None:
            return None
        return value.astimezone().isoformat(timespec="microseconds")


#: The asset of the session snapshot, which every run uploads.
SNAPSHOT_ASSET = "session.json"

#: The asset of the configurations a completed run wrote back, by subject ID (#307).
SUBJECT_CONFIGS_ASSET = "subject-configs.json"


class SessionRuntimeState(BaseModel):
    day: str = Field(default_factory=lambda: datetime.now(UTC).date().isoformat())
    last_session_id: int = Field(default=0, ge=0)


class RuntimeState(BaseModel):
    session: SessionRuntimeState = Field(default_factory=SessionRuntimeState)


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp = tempfile.mkstemp(
        dir=str(path.parent),
        prefix=path.name,
        suffix=".tmp",
    )

    try:
        with os.fdopen(fd, "w", encoding="utf-8") as file:
            file.write(text)
            file.flush()
            os.fsync(file.fileno())
        os.replace(tmp, path)
    finally:
        try:
            os.remove(tmp)
        except FileNotFoundError:
            pass


@dataclass
class RuntimeStateStore:
    path: Path

    def _today(self) -> str:
        return datetime.now(UTC).date().isoformat()

    def _load(self) -> RuntimeState:
        if not self.path.exists():
            return RuntimeState()

        try:
            return RuntimeState.model_validate_json(self.path.read_text())
        except ValueError, ValidationError:
            return RuntimeState()

    def _save(self, state: RuntimeState) -> None:
        _atomic_write(self.path, state.model_dump_json())

    @property
    def session_id(self) -> int:
        today = self._today()
        state = self._load()

        if state.session.day != today:
            state.session.day = today
            state.session.last_session_id = 0

        state.session.last_session_id += 1
        self._save(state)
        return state.session.last_session_id


@dataclass
class SessionSnapshotStore:
    path: Path

    def save(self, snapshot: Mapping[str, object]) -> None:
        text = json.dumps(snapshot, ensure_ascii=False, indent=2)
        _atomic_write(self.path, text)


class Session(BaseModel):
    config: SessionConfig
    mxbi_config: MXBIModel = Field(exclude=True)
    state: SessionState
    device_name: str = Field(default="mxbi", exclude=True)
    """The device name in cogmote, the rig's name in reports."""

    _session_store: RuntimeStateStore | None = PrivateAttr(default=None)
    _stage_definitions: Mapping[str, StageDefinition] = PrivateAttr(
        default_factory=dict
    )
    _snapshot_store: SessionSnapshotStore | None = PrivateAttr(default=None)
    _animal_snapshot_stores: dict[str, SessionSnapshotStore] = PrivateAttr(
        default_factory=dict
    )
    _data_root: Path | None = PrivateAttr(default=None)
    _uploads: dict[str, Path] = PrivateAttr(default_factory=dict)
    _upload_listener: Callable[[str, Path], None] | None = PrivateAttr(default=None)
    _uploads_results: bool = PrivateAttr(default=False)

    @property
    def experimenter(self) -> str:
        return self.config.experimenter

    @property
    def reward_type(self) -> RewardEnum:
        return self.config.reward_type

    @property
    def send_email(self) -> bool:
        return self.config.send_email

    @property
    def note(self) -> str:
        return self.config.note

    @property
    def default_scene(self) -> str:
        return self.config.default_scene

    @property
    def unknown_animal_as(self) -> str:
        return self.config.unknown_animal_as

    @property
    def fault_fallback(self) -> str:
        return self.config.fault_fallback

    @property
    def hide_cursor(self) -> bool:
        return self.config.hide_cursor

    @property
    def fullscreen(self) -> bool:
        return self.config.fullscreen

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
    def data_path(self) -> Path | None:
        return self.state.data_path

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
    def absolute_data_path(self) -> Path | None:
        if self.state.data_path is None or self._data_root is None:
            return None
        return self._data_root / self.state.data_path

    @property
    def data_root(self) -> Path | None:
        return self._data_root

    def animal_data_path(self, animal: str) -> Path:
        if self.state.data_path is None:
            raise RuntimeError("Session is not started")
        if animal not in self.state.animals:
            raise ValueError(f"animal {animal} not found")
        return Path(animal) / self.state.data_path

    def absolute_animal_data_path(self, animal: str) -> Path:
        if self._data_root is None:
            raise RuntimeError("Session is not started")
        return self._data_root / self.animal_data_path(animal)

    @property
    def screenshot_data_path(self) -> Path:
        if self.state.data_path is None:
            raise RuntimeError("Session is not started")
        return Path("screenshot") / self.state.data_path

    @property
    def absolute_screenshot_data_path(self) -> Path:
        if self._data_root is None:
            raise RuntimeError("Session is not started")
        return self._data_root / self.screenshot_data_path

    @property
    def participant_data_paths(self) -> tuple[Path, ...]:
        return tuple(
            self.animal_data_path(animal) for animal in self._animal_snapshot_stores
        )

    @property
    def stage_data_paths(self) -> Mapping[str, Mapping[str, Path]]:
        return self.state.stage_data_paths

    def register_stage_data_path(self, *, animal: str, stage: str) -> Path:
        path = self.animal_data_path(animal) / stage
        paths_by_animal = self.state.stage_data_paths.setdefault(stage, {})
        if paths_by_animal.get(animal) == path:
            return path

        paths_by_animal[animal] = path
        self.checkpoint()
        return path

    @property
    def uploads_results(self) -> bool:
        """The run uploads the files the experiment names with its results."""
        return self._uploads_results

    def set_uploads_results(self, uploads: bool) -> None:
        self._uploads_results = uploads

    def add_upload(self, path: Path | str) -> None:
        """Name a file to upload with this run; see ``MXBIFlow.upload_file``.

        Raises ``RuntimeError`` when the run uploads no results.
        """
        if not self._uploads_results:
            raise RuntimeError(
                f"cannot upload {path}: the experiment declares no CogMatrix session "
                "(run_experiment(cogmatrix_session=CogMatrixSession()))"
            )
        if self._data_root is None or self.state.data_path is None:
            raise RuntimeError("Session is not started")
        resolved = Path(path).resolve()
        name = upload_name(resolved, self._data_root, self.state.data_path)
        if name in (SNAPSHOT_ASSET, SUBJECT_CONFIGS_ASSET):
            raise ValueError(f"{resolved}: {name} is an asset of the run itself")
        known = self._uploads.get(name)
        if known == resolved:
            return
        if known is not None:
            raise ValueError(f"{resolved} and {known} would both upload as {name}")
        self._uploads[name] = resolved
        if self._upload_listener is not None:
            self._upload_listener(name, resolved)

    def on_upload(self, listener: Callable[[str, Path], None]) -> None:
        """Call ``listener`` for each file named so far and from now on."""
        self._upload_listener = listener
        for name, path in self._uploads.items():
            listener(name, path)

    def set_session_store(self, store: RuntimeStateStore) -> None:
        self._session_store = store

    def set_stage_definitions(self, stages: Mapping[str, StageDefinition]) -> None:
        """The stages with a configuration model, by stage name."""
        self._stage_definitions = stages

    def set_stage_config(
        self,
        new_config: BaseModel,
        *,
        animal: str | None = None,
        stage: str | None = None,
    ) -> None:
        """Change the animal's configuration of the stage, the current ones by default (#307).

        The animal keeps the fields of ``new_config`` that differ from the stage
        default as its own defaults for the stage; a completed run writes them back.
        Raises ``ValueError`` for a stage without a configuration model or values that
        do not fit it, and
        ``TypeError`` unless ``new_config`` is an instance of the stage's model.
        """
        state = self._resolve_animal(animal)
        name = state.current_stage_name if stage is None else stage
        definition = self._stage_definitions.get(name)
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

    def set_snapshot_store(self, store: SessionSnapshotStore) -> None:
        self._snapshot_store = store

    def snapshot(self) -> dict[str, object]:
        return self.model_dump(mode="json")

    def checkpoint(self) -> None:
        snapshot = self.snapshot()
        if self._snapshot_store is not None:
            self._snapshot_store.save(snapshot)
        for store in self._animal_snapshot_stores.values():
            store.save(snapshot)

    def start(self, data_root: Path) -> None:
        if self.state.start_at is not None:
            raise RuntimeError("Session is already started")

        if self._session_store is not None and self.state.session_id == 0:
            self.state.session_id = self._session_store.session_id

        self.state.start_at = datetime.now(UTC)
        self._data_root = data_root.resolve()
        self.state.data_path = Path(self.state.start_at.strftime("%Y%m%d")) / str(
            self.state.session_id
        )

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
        if self._data_root is not None:
            self._ensure_animal_snapshot_store(animal)
        self.checkpoint()

    def _ensure_animal_snapshot_store(self, animal: str) -> None:
        if animal in self._animal_snapshot_stores:
            return
        self._animal_snapshot_stores[animal] = SessionSnapshotStore(
            self.absolute_animal_data_path(animal) / "session.json"
        )

    def set_current_stage(self, stage: StageState | str) -> None:
        animal = self.require_current_animal()
        if isinstance(stage, str):
            stage = StageState(stage_name=stage, level=self._first_level(stage))

        animal.current_stage_name = stage.stage_name
        animal.stages.setdefault(stage.stage_name, stage)
        self.checkpoint()

    def _first_level(self, stage: str) -> int:
        """Where an animal starts in a stage it was not in: level 1, 0 without levels."""
        definition = self._stage_definitions.get(stage)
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

        stage_order = self.config.stage_order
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
