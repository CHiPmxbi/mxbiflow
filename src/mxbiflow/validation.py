"""Check a run's hardware, stages and subjects before it starts (#343).

pydantic validates the fields of a configuration on their own; whether they fit
the experiment depends on the stages it registers, checked here.
"""

from collections.abc import Collection

from pydantic import BaseModel

from .driver import MXBIModel
from .errors import RunRefused, reasons
from .models.session import SessionConfig
from .models.stage_config import StageConfig, merge_overrides
from .models.subject import Subject
from .scene import Scene, SceneManager


class UnfitConfigError(RunRefused):
    """The configuration does not fit the experiment; the message lists every reason."""


def check_session_config(config: SessionConfig, scene_manager: SceneManager) -> None:
    """Raise :class:`UnfitConfigError` unless ``config`` fits the experiment's stages.

    Every named stage must be registered, every stage's default and every
    subject's own defaults merged over it must be valid with no unknown field,
    and each subject's stage must have its level.
    """
    scenes = scene_manager.scenes
    unknown = unknown_stages(config, scenes)
    if unknown:
        raise UnfitConfigError(
            f"unknown stages {', '.join(unknown)}; "
            f"this experiment registers {', '.join(sorted(scenes))}"
        )
    problems: list[str] = []
    for name, scene in scenes.items():
        try:
            _stage_config(scene, config)
        except (OSError, ValueError) as error:
            problems += [f"stage {name}: {reason}" for reason in reasons(error)]
    if problems:
        raise UnfitConfigError("; ".join(problems))
    for subject in config.subjects:
        for name in {*subject.config.stages, subject.config.stage}:
            try:
                stage = _stage_config(scenes[name], config, subject)
                if name == subject.config.stage:
                    _check_level(scenes[name], stage, subject.config.level)
            except ValueError as error:
                problems += [
                    f"{subject.name}, stage {name}: {reason}"
                    for reason in reasons(error)
                ]
    if problems:
        raise UnfitConfigError("; ".join(problems))


def check_hardware(hardware: MXBIModel) -> None:
    """Raise :class:`UnfitConfigError` unless a rewarder and a detector are enabled.

    Enabled devices of one kind need different IDs: only one of two would work.
    """
    problems: list[str] = []
    for kind, devices in (
        ("rewarder", hardware.rewarders),
        ("detector", hardware.detectors),
    ):
        ids = [device.id for device in devices if device.enabled]
        if not ids:
            problems.append(f"no {kind} is enabled")
        repeated = sorted({id for id in ids if ids.count(id) > 1})
        if repeated:
            problems.append(f"several enabled {kind}s have ID {repeated}")
    if problems:
        raise UnfitConfigError("; ".join(problems))


def unknown_stages(config: SessionConfig, stages: Collection[str]) -> list[str]:
    """The stages ``config`` names that are not among ``stages``."""
    named = {
        *config.stage_order,
        *config.stage_configs,
        *(subject.config.stage for subject in config.subjects),
        *(stage for subject in config.subjects for stage in subject.config.stages),
        *(stage for stage in (config.default_scene, config.fault_fallback) if stage),
    }
    return sorted(named.difference(stages))


def _stage_config(
    scene: type[Scene], config: SessionConfig, subject: Subject | None = None
) -> BaseModel | None:
    """The stage's validated configuration, ``None`` for a stage without a model."""
    overrides = {} if subject is None else subject.config.stages.get(scene.name(), {})
    if scene.config_model is None:
        if overrides or scene.name() in config.stage_configs:
            raise ValueError("the stage takes no configuration")
        return None
    return scene.config_model.model_validate(
        merge_overrides(scene.config_default(config.stage_configs), overrides),
        extra="forbid",
    )


def _check_level(scene: type[Scene], stage: BaseModel | None, level: int) -> None:
    if isinstance(stage, StageConfig):
        stage.level(level)
        return
    ids = scene.level_ids()
    if ids and level not in ids:
        raise ValueError(f"no level {level}; the stage has {len(ids)} levels")
