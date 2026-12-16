"""The experiment manifest that ``main.py --manifest`` prints (CHiPmxbi/mxbiflow#201).

It describes what cogmote needs of an installed experiment: its framework, the JSON
Schemas of a configuration's ``session``, ``hardware`` and ``remote``
(:class:`~mxbiflow.cogsoma.dto.remote.RemoteConfiguration`), and its stages in registration
order with titles, levels, configuration schema and template, the default in
``config.json``. The
schemas are pydantic's, as they are. It is written at deploy time, so building it
touches no window, hardware or run.
"""

import tomllib
from pathlib import Path
from typing import Any

from ...driver import MXBIModel
from ...models.session import SessionConfig
from ...models.stage_config import StageLevel
from ...scene import Scene, SceneManager
from ...scene.idle.idle import IDLE
from ..dto.manifest import ExperimentManifest, StageManifest
from ..dto.remote import RemoteConfig

MANIFEST_VERSION = 4


def experiment_manifest(
    scene_manager: SceneManager, base_path: Path
) -> ExperimentManifest:
    """Return the manifest of the experiment at ``base_path`` with its registered stages."""
    project = _project(base_path)
    stages = tuple(
        stage_manifest(scene)
        for scene in scene_manager.scenes.values()
        if scene is not IDLE
    )
    return ExperimentManifest(
        manifest_version=MANIFEST_VERSION,
        framework="mxbiflow",
        name=project["name"],
        version=project["version"],
        session=SessionConfig.model_json_schema(),
        hardware=MXBIModel.model_json_schema(),
        remote=RemoteConfig.model_json_schema(),
        stages=stages,
    )


def experiment_name(base_path: Path) -> str:
    """The experiment's package name, as the manifest names it."""
    return str(_project(base_path)["name"])


def _project(base_path: Path) -> dict[str, Any]:
    text = (base_path / "pyproject.toml").read_text(encoding="utf-8")
    return tomllib.loads(text)["project"]


def stage_manifest(scene: type[Scene]) -> StageManifest:
    """Return the manifest's entry for the stage ``scene``."""
    return StageManifest(
        name=scene.name(),
        title=scene.title or scene.name().replace("_", " ").capitalize(),
        description=scene.description,
        levels=tuple(StageLevel(id=id) for id in scene.level_ids()),
        config_schema=(
            scene.config_model.model_json_schema()
            if scene.config_model is not None
            else None
        ),
        template=scene.template(),
    )
