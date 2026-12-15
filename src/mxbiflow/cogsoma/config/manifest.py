"""The experiment manifest that ``run_experiment --manifest`` prints (CHiPmxbi/mxbiflow#201).

It describes what cogmote needs of an installed experiment: its framework, its settings
with their JSON Schemas (the rig hardware configuration per device, #210, and the
experiment configuration per run), and its stages in registration order with titles,
levels, configuration schema and ``config.json`` template. It is written at deploy
time, so building it touches no window, hardware or run.
"""

import json
import tomllib
from pathlib import Path
from typing import Any

from ...driver import MXBIModel
from ...models.stage_config import DEFAULT_KEY
from ...scene import Scene, SceneManager
from ...scene.idle.idle import IDLE
from ..dto.cogmote import experiment_config_schema
from ..dto.manifest import (
    ExperimentManifest,
    ManifestSetting,
    SettingScope,
    StageLevel,
    StageManifest,
)
from ..dto.schema import inlined_json_schema

MANIFEST_VERSION = 2


def experiment_manifest(
    scene_manager: SceneManager, base_path: Path
) -> ExperimentManifest:
    """Return the manifest of the experiment at ``base_path`` with its registered stages.

    The run settings declare each subject's configuration with the stages'
    schemas, every field optional, for its own defaults (#307).
    """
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
        settings=(
            ManifestSetting(
                key="hardware",
                scope=SettingScope.DEVICE,
                config_schema=inlined_json_schema(MXBIModel),
            ),
            ManifestSetting(
                key="session",
                scope=SettingScope.RUN,
                config_schema=experiment_config_schema(
                    {
                        stage.name: stage.config_schema
                        for stage in stages
                        if stage.config_schema is not None
                    }
                ),
            ),
        ),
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
    if scene.config_template is None:
        template = None
        levels = scene.level_table.get(DEFAULT_KEY, [])
    else:
        template = json.loads(scene.config_template.read_text(encoding="utf-8"))
        levels = [int(id) for id in template.get(DEFAULT_KEY, {}).get("levels", {})]
    return StageManifest(
        name=scene.name(),
        title=scene.title or scene.name().replace("_", " ").capitalize(),
        description=scene.description,
        levels=tuple(StageLevel(id=id) for id in sorted(levels)),
        config_schema=(
            inlined_json_schema(scene.config_model)
            if scene.config_model is not None
            else None
        ),
        template=template,
    )
