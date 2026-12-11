"""Build a run from its configuration, whatever the configuration's source (#301).

The launch adapters, the local one (:mod:`mxbiflow.local_run`) and the one for
runs from cogmote (:mod:`mxbiflow.cogsoma.run`), build a :class:`RunConfig` and
pass it to :func:`init_gameloop`; the run never learns where it came from.
"""

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial

from .commands import CommandRegistry
from .core.config_store import ConfigStore
from .core.context import TrialPublisher
from .core.path import get_runtime_state_path
from .driver import MXBI, MXBIModel
from .driver import build_mxbi as build_driver_mxbi
from .gameloop.detector_bridge import DetectorBridge
from .gameloop.game import Game, RemoteControl
from .models.animal import Animal, StageState
from .models.session import RuntimeStateStore, Session, SessionConfig, SessionState
from .models.stage_config import StageDefinition
from .scene import SceneManager
from .utils.logger import logger


@dataclass(frozen=True)
class RunConfig:
    """Everything a run is configured with, from one source.

    ``store`` keeps the animals' configurations once the run completes
    (:meth:`~mxbiflow.models.session.Session.save_animal_configs`); without one
    they stay in memory. ``uploads_results`` lets the experiment name files to upload
    with the run's results. ``trial_publisher`` and ``remote_control`` build
    the optional parts of the run: one reports each trial, the other runs
    commands from outside the rig; a run without them does neither.
    """

    session: SessionConfig
    hardware: MXBIModel
    device_name: str
    store: ConfigStore[SessionConfig] | None = None
    uploads_results: bool = False
    trial_publisher: Callable[[Session], TrialPublisher] | None = None
    remote_control: Callable[[CommandRegistry], RemoteControl] | None = None


def init_gameloop(
    scene_manager: SceneManager, config: RunConfig, max_fps: int = 60
) -> Game:
    """
    Initialize the game loop with MXBI, session, and detector bridge.

    Parameters
    ----------
    scene_manager : SceneManager
        The scene manager instance to be used by the game.
    config : RunConfig
        The run's configuration, from whichever source.
    max_fps : int, optional
        Maximum frames per second for the game loop. Must be >= 1.

    Returns
    -------
    Game
        The initialized game instance ready to run.

    Notes
    -----
    This function orchestrates the initialization of all core components
    required for the MXBI game loop to function.
    """
    mxbi = build_mxbi(config.hardware)
    session = init_session(
        config.session,
        config.hardware,
        config_store=config.store,
        device_name=config.device_name,
    )
    session.set_stage_definitions(
        {
            scene.name(): StageDefinition(
                model=scene.config_model,
                default=partial(scene.config_default, config.session.stage_configs),
            )
            for scene in scene_manager.scenes.values()
            if scene.config_model is not None
        }
    )
    session.set_uploads_results(config.uploads_results)

    animals_map = {
        animal.config.rfid_tag: animal.config.name
        for animal in session.animals.values()
    }
    detector_bridge = DetectorBridge(mxbi.detector, animals_map)

    return Game(
        session,
        scene_manager,
        detector_bridge,
        mxbi,
        max_fps=max_fps,
        trial_publisher=config.trial_publisher,
        remote_control=config.remote_control,
    )


def build_mxbi(mxbi_config: MXBIModel) -> MXBI:
    return build_driver_mxbi(mxbi_config, logger)


def init_session(
    session_config: SessionConfig,
    mxbi_config: MXBIModel,
    *,
    config_store: ConfigStore[SessionConfig] | None = None,
    device_name: str = "mxbi",
) -> Session:
    store = RuntimeStateStore(get_runtime_state_path())

    animal_dict: dict[str, Animal] = {}
    for animal_config in session_config.animals:
        train_state = StageState(
            stage_name=animal_config.stage,
            initial_level=animal_config.level,
            level=animal_config.level,
        )
        animal_state = Animal(
            config=animal_config,
            current_stage_name=train_state.stage_name,
            stages={train_state.stage_name: train_state},
            own_defaults=dict(animal_config.stages),
        )
        animal_dict[animal_config.name] = animal_state

    session = Session(
        config=session_config,
        mxbi_config=mxbi_config,
        state=SessionState(animals=animal_dict),
        device_name=device_name,
    )
    session.set_session_store(store)
    if config_store is not None:
        session.set_config_store(config_store)

    return session
