"""Build the game loop from a run's configuration."""

import sys
from collections.abc import Generator
from contextlib import contextmanager
from functools import partial
from pathlib import Path

from .core.configuration import Configuration
from .core.hardware import hardware_lock, read_hardware
from .core.path import get_base_path, get_data_dir_path, get_runtime_state_path
from .driver import MXBI, MXBIModel
from .driver import build_mxbi as build_driver_mxbi
from .errors import RunRefused
from .gameloop.detector_bridge import DetectorBridge
from .gameloop.game import Game
from .models.session import Session
from .models.session_config import SessionConfig
from .models.session_counter import SessionCounter
from .models.stage_config import StageDefinition
from .scene import SceneManager
from .utils.logger import logger
from .validation import check_hardware, check_session_config


def _entry(root: Path) -> str | None:
    """Identify the Python module or experiment script without arguments or host paths."""
    spec = getattr(sys.modules["__main__"], "__spec__", None)
    if spec is not None:
        return f"-m {spec.name}"
    if not sys.argv or sys.argv[0] in ("", "-", "-c"):
        return None
    path = Path(sys.argv[0]).resolve()
    if path.is_relative_to(root.resolve()):
        return path.relative_to(root.resolve()).as_posix()
    return path.name


def init_gameloop(
    scene_manager: SceneManager,
    session_config: SessionConfig,
    hardware: MXBIModel,
    *,
    experiment: str,
) -> Game:
    """
    Check the configuration and put the run's parts together; ``with game:`` opens them.

    Parameters
    ----------
    scene_manager : SceneManager
        The scene manager instance to be used by the game.
    session_config : SessionConfig
        What the run does.
    experiment : str
        Stable name declared by the experiment author.
    hardware : MXBIModel
        The rig it runs on.

    Returns
    -------
    Game
        The run, not started yet.

    Raises
    ------
    RunRefused
        The configuration does not fit the hardware or the registered stages. It
        is checked before any hardware opens.
    """
    if not session_config.subjects:
        raise RunRefused("at least one subject is required")
    check_hardware(hardware)
    check_session_config(session_config, scene_manager)
    mxbi = build_mxbi(hardware)
    session = Session(
        session_config,
        experiment=experiment,
        stages=stage_definitions(scene_manager, session_config),
        counter=SessionCounter(get_runtime_state_path()),
        data_root=get_data_dir_path(),
        entry=_entry(get_base_path()),
    )

    animals_map = {animal.rfid_tag: animal.name for animal in session.animals.values()}
    detector_bridge = DetectorBridge(mxbi.detector, animals_map)

    configuration = Configuration(session=session_config, hardware=hardware)
    return Game(
        configuration,
        session,
        scene_manager,
        detector_bridge,
        mxbi,
    )


def build_mxbi(mxbi_config: MXBIModel) -> MXBI:
    return build_driver_mxbi(mxbi_config, logger)


def stage_definitions(
    scene_manager: SceneManager, config: SessionConfig
) -> dict[str, StageDefinition]:
    """The registered stages with a configuration model, by name."""
    return {
        scene.name(): StageDefinition(
            model=scene.config_model,
            default=partial(scene.config_default, config.stage_configs),
            progress=scene.progress,
        )
        for scene in scene_manager.scenes.values()
        if scene.config_model is not None
    }


@contextmanager
def Experiment(
    scenes: SceneManager, flow: SessionConfig, *, experiment: str = "Experiment"
) -> Generator[Game]:
    """Lock and prepare local resources. Behaviour starts only at game.run()."""
    with hardware_lock():
        hardware, _ = read_hardware()
        with init_gameloop(scenes, flow, hardware, experiment=experiment) as game:
            yield game
