import json
from abc import ABC, abstractmethod
from collections.abc import Mapping
from pathlib import Path
from typing import Any, ClassVar

from inflection import underscore
from pydantic import BaseModel
from pygame.event import Event
from pygame.surface import Surface

from ..core.context import MXBIFlow
from ..models.levels import Levels
from ..models.session import Session
from ..models.stage_config import DEFAULT_KEY, LEVELS_KEY


class Scene(ABC):
    # How the stage is shown to people.
    title: ClassVar[str] = ""
    description: ClassVar[str] = ""
    # The stage configuration model and its config.json, the default template.
    config_model: ClassVar[type[BaseModel] | None] = None
    config_template: ClassVar[Path | None] = None
    # What the stage keeps about each animal between runs. Levels need a level table:
    # a StageConfig as the configuration model.
    progress: ClassVar[type[Levels] | None] = None

    @classmethod
    def template(cls) -> dict[str, Any] | None:
        """Return the default in the stage's ``config.json``, ``None`` without one.

        Raises ``ValueError`` for a file with other entries: a subject's own defaults
        belong in its ``SubjectConfig.stages``.
        """
        if cls.config_template is None:
            return None
        document = json.loads(cls.config_template.read_text(encoding="utf-8"))
        extra = sorted(set(document) - {DEFAULT_KEY})
        if extra:
            raise ValueError(
                f"{cls.config_template} has entries {', '.join(extra)}; a subject's "
                "own defaults belong in its SubjectConfig.stages"
            )
        if DEFAULT_KEY not in document:
            raise ValueError(f"{cls.config_template} has no {DEFAULT_KEY!r} entry")
        return document[DEFAULT_KEY]

    @classmethod
    def level_ids(cls) -> list[int]:
        """Return the levels in the stage's template, none for a stage without levels."""
        template = cls.template()
        if cls.progress is None or template is None:
            return []
        return [row["id"] for row in template[LEVELS_KEY]]

    @classmethod
    def config_default(
        cls, stage_configs: Mapping[str, Mapping[str, Any]]
    ) -> dict[str, Any]:
        """Return this stage's default for a run configured with ``stage_configs``.

        It is the configuration given for this stage, else its template. Raises
        ``ValueError`` when there is neither.
        """
        config = stage_configs.get(cls.name(), cls.template())
        if config is None:
            raise ValueError(f"stage {cls.name()} has no config template")
        return dict(config)

    @classmethod
    def config_document(cls, session: Session) -> dict[str, Any]:
        """Return the stage's configuration document in the run of ``session``.

        It maps ``"default"`` to :meth:`config_default` and each animal with own
        defaults for this stage to them, as they are now:
        :meth:`~mxbiflow.models.session.Session.set_stage_config` changes them. Pass it
        to :func:`~mxbiflow.models.stage_config.for_animal`.
        """
        return {
            DEFAULT_KEY: cls.config_default(session.config.stage_configs),
            **session.stage_config_document(cls.name()),
        }

    @classmethod
    def name(cls) -> str:
        """Return the canonical snake-case scene name."""
        return underscore(cls.__name__)

    def __init__(self, mxbiflow: MXBIFlow) -> None:
        self._mxbiflow = mxbiflow
        self._running: bool = False

    @abstractmethod
    def start(self) -> None: ...

    @abstractmethod
    def quit(self) -> None: ...

    @property
    def running(self) -> bool:
        return self._running

    @abstractmethod
    def handle_event(self, event: Event) -> None: ...

    @abstractmethod
    def update(self, dt_s: float) -> None: ...

    @abstractmethod
    def draw(self, screen: Surface) -> None: ...
