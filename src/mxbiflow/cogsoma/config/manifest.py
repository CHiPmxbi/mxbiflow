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
from ..dto.schema import inlined_json_schema

MANIFEST_VERSION = 2


def experiment_manifest(scene_manager: SceneManager, base_path: Path) -> dict[str, Any]:
    """Return the manifest of the experiment at ``base_path`` with its registered stages.

    The run settings declare each subject's configuration with the stages'
    schemas, every field optional, for its own defaults (#307).
    """
    project = _project(base_path)
    stages = [
        stage_manifest(scene)
        for scene in scene_manager.scenes.values()
        if scene is not IDLE
    ]
    return {
        "manifest_version": MANIFEST_VERSION,
        "framework": "mxbiflow",
        "name": project["name"],
        "version": project["version"],
        "settings": [
            {
                "key": "hardware",
                "scope": "device",
                "schema": inlined_json_schema(MXBIModel),
            },
            {
                "key": "session",
                "scope": "run",
                "schema": experiment_config_schema(
                    {
                        stage["name"]: stage["schema"]
                        for stage in stages
                        if stage["schema"] is not None
                    }
                ),
            },
        ],
        "stages": stages,
    }


def experiment_name(base_path: Path) -> str:
    """The experiment's package name, as the manifest names it."""
    return str(_project(base_path)["name"])


def _project(base_path: Path) -> dict[str, Any]:
    text = (base_path / "pyproject.toml").read_text(encoding="utf-8")
    return tomllib.loads(text)["project"]


def stage_manifest(scene: type[Scene]) -> dict[str, Any]:
    """Return the manifest's entry for the stage ``scene``."""
    template: dict[str, Any] | None = None
    if scene.config_template is not None:
        template = json.loads(scene.config_template.read_text(encoding="utf-8"))
    if template is not None:
        rows: dict[str, Any] = template.get(DEFAULT_KEY, {}).get("levels", {})
        levels = [{"id": int(key), **row} for key, row in rows.items()]
    else:
        levels = [{"id": id} for id in scene.level_table.get(DEFAULT_KEY, [])]
    return {
        "name": scene.name(),
        "title": scene.title or scene.name().replace("_", " ").capitalize(),
        "description": scene.description,
        "levels": sorted(levels, key=lambda level: level["id"]),
        "schema": (
            inlined_json_schema(scene.config_model)
            if scene.config_model is not None
            else None
        ),
        "template": template,
    }
