"""Build the game loop from a run's configuration."""

from functools import partial

from .core.path import get_runtime_state_path
from .driver import MXBI, MXBIModel
from .driver import build_mxbi as build_driver_mxbi
from .gameloop.detector_bridge import DetectorBridge
from .gameloop.game import Game
from .models.animal import Animal, StageState
from .models.session import RuntimeStateStore, Session, SessionConfig, SessionState
from .models.stage_config import StageDefinition
from .scene import SceneManager
from .utils.logger import logger
from .validation import check_hardware, check_session_config


def init_gameloop(
    scene_manager: SceneManager,
    session_config: SessionConfig,
    hardware: MXBIModel,
    *,
    max_fps: int = 60,
) -> Game:
    """
    Initialize the game loop with MXBI, session, and detector bridge.

    Parameters
    ----------
    scene_manager : SceneManager
        The scene manager instance to be used by the game.
    session_config : SessionConfig
        What the run does.
    hardware : MXBIModel
        The rig it runs on.
    max_fps : int, optional
        Maximum frames per second for the game loop. Must be >= 1.

    Returns
    -------
    Game
        The initialized game instance ready to run.

    Raises
    ------
    RunRefused
        The configuration does not fit the hardware or the registered stages. It
        is checked before any hardware opens.
    """
    check_hardware(hardware)
    check_session_config(session_config, scene_manager)
    mxbi = build_mxbi(hardware)
    session = init_session(session_config, hardware)
    session.set_stage_definitions(
        {
            scene.name(): StageDefinition(
                model=scene.config_model,
                default=partial(scene.config_default, session_config.stage_configs),
            )
            for scene in scene_manager.scenes.values()
            if scene.config_model is not None
        }
    )

    animals_map = {animal.rfid_tag: animal.name for animal in session.animals.values()}
    detector_bridge = DetectorBridge(mxbi.detector, animals_map)

    return Game(session, scene_manager, detector_bridge, mxbi, max_fps=max_fps)


def build_mxbi(mxbi_config: MXBIModel) -> MXBI:
    return build_driver_mxbi(mxbi_config, logger)


def init_session(session_config: SessionConfig, mxbi_config: MXBIModel) -> Session:
    store = RuntimeStateStore(get_runtime_state_path())

    animal_dict: dict[str, Animal] = {}
    for subject in session_config.subjects:
        stage = StageState(
            stage_name=subject.config.stage,
            initial_level=subject.config.level,
            level=subject.config.level,
        )
        animal_dict[subject.name] = Animal(
            subject=subject,
            current_stage_name=stage.stage_name,
            stages={stage.stage_name: stage},
            own_defaults=dict(subject.config.stages),
        )

    session = Session(
        config=session_config,
        mxbi_config=mxbi_config,
        state=SessionState(animals=animal_dict),
    )
    session.set_session_store(store)

    return session
