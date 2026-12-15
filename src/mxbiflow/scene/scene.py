import json
from abc import ABC, abstractmethod
from collections.abc import Mapping
from pathlib import Path
from typing import Any, ClassVar

from inflection import underscore
from pydantic import BaseModel
from pygame.event import Event
from pygame.surface import Surface

from ..models.stage_config import DEFAULT_KEY, LEVELS_KEY


class Scene(ABC):
    # The levels of a stage whose config.json has no level table.
    level_table: ClassVar[dict[str, list[int]]] = {}
    # Shown in cogmote and the experiment manifest (CHiPmxbi/mxbiflow#201).
    title: ClassVar[str] = ""
    description: ClassVar[str] = ""
    # The stage configuration model and its config.json, the default template.
    config_model: ClassVar[type[BaseModel] | None] = None
    config_template: ClassVar[Path | None] = None

    @classmethod
    def level_ids(cls) -> list[int]:
        """Return the stage's levels: its template's, else those of ``level_table``."""
        if cls.config_template is not None:
            document = json.loads(cls.config_template.read_text(encoding="utf-8"))
            default = document.get(DEFAULT_KEY, {})
            if LEVELS_KEY in default:
                return [row["id"] for row in default[LEVELS_KEY]]
        return cls.level_table.get(DEFAULT_KEY, [])

    @classmethod
    def config_default(
        cls, stage_configs: Mapping[str, Mapping[str, Any]]
    ) -> dict[str, Any]:
        """Return this stage's default for a run configured with ``stage_configs``.

        It is the default of the document cogmote sent for this stage, else of the
        stage's ``config.json`` template. Raises ``ValueError`` for a document with
        entries besides the default: an animal's own defaults belong in its
        ``AnimalConfig.stages`` (#307).
        """
        document = stage_configs.get(cls.name())
        if document is None:
            if cls.config_template is None:
                raise ValueError(f"stage {cls.name()} has no config template")
            document = json.loads(cls.config_template.read_text(encoding="utf-8"))
        extra = sorted(set(document) - {DEFAULT_KEY})
        if extra:
            raise ValueError(
                f"the configuration of stage {cls.name()} has entries "
                f"{', '.join(extra)}; an animal's own defaults belong in its "
                "AnimalConfig.stages"
            )
        if DEFAULT_KEY not in document:
            raise ValueError(
                f"the configuration of stage {cls.name()} has no {DEFAULT_KEY!r} entry"
            )
        return dict(document[DEFAULT_KEY])

    @classmethod
    def config_document(cls) -> dict[str, Any]:
        """Return this run's stage configuration document.

        It maps ``"default"`` to :meth:`config_default` and each animal with own
        defaults for this stage to them (#307), as they are now:
        :meth:`~mxbiflow.models.session.Session.set_stage_config` changes them.
        Pass it to :func:`~mxbiflow.models.stage_config.for_animal`.
        """
        from ..core.context import get_mxbiflow

        session = get_mxbiflow().session
        return {
            DEFAULT_KEY: cls.config_default(session.config.stage_configs),
            **session.stage_config_document(cls.name()),
        }

    @classmethod
    def name(cls) -> str:
        """Return the canonical snake-case scene name."""
        return underscore(cls.__name__)

    def __init__(self) -> None:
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
