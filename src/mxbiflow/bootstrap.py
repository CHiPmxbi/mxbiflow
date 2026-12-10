import socket
from collections.abc import Sequence
from dataclasses import dataclass

from pymotego import Client

from .core.config_store import ConfigStore
from .core.path import get_config_session_path, get_runtime_state_path
from .driver import MXBI, MXBIModel
from .driver import build_mxbi as build_driver_mxbi
from .gameloop.detector_bridge import DetectorBridge
from .gameloop.game import Game
from .infra.cogmote_config import (
    experiment_config,
    read_cogmote_config,
    session_config_from_experiment,
)
from .infra.hardware_config import (
    cogmote_device_name,
    cogmote_hardware_config,
    local_hardware_config,
)
from .models.animal import Animal, StageState
from .models.experiment import Progress
from .models.session import RuntimeStateStore, Session, SessionConfig, SessionState
from .scene import SceneManager
from .utils.logger import logger


@dataclass(frozen=True)
class RunConfig:
    """Everything a run is configured with, from one source.

    A run ``from_cogmote`` keeps each animal's progress in memory and records
    it in CogMatrix (#285); a local run makes no request to cogmoteGO or
    CogMatrix, and keeps it in ``store``, the local session file.
    """

    session: SessionConfig
    hardware: MXBIModel
    device_name: str
    from_cogmote: bool
    store: ConfigStore[SessionConfig] | None = None
    progress_model: type[Progress] = Progress


def cogmote_run_config(
    stages: Sequence[str],
    client: Client | None = None,
    *,
    progress_model: type[Progress] = Progress,
) -> RunConfig:
    """Return the configuration of a run from cogmote, read from cogmoteGO.

    Raises :class:`~mxbiflow.infra.cogmote_config.CogmoteConfigError` (or its
    :class:`~mxbiflow.infra.hardware_config.HardwareConfigError`) when cogmoteGO
    is unreachable, has no experiment, hardware preset or device name, or sends
    one that cannot start a run.
    """
    config = read_cogmote_config(client)
    hardware = cogmote_hardware_config(config)
    device_name = cogmote_device_name(config)
    session = session_config_from_experiment(
        experiment_config(config), stages=stages, progress_model=progress_model
    )
    return RunConfig(
        session=session,
        hardware=hardware,
        device_name=device_name,
        from_cogmote=True,
        progress_model=progress_model,
    )


def local_run_config() -> RunConfig:
    """Return the configuration of a local run: the experiment's own files.

    Raises :class:`~mxbiflow.infra.hardware_config.HardwareConfigError`
    without a usable ``config/mxbi.json``, and
    :class:`~mxbiflow.core.config_store.InvalidConfigError` for an invalid
    session file.
    """
    store = ConfigStore(get_config_session_path(), SessionConfig)
    return RunConfig(
        session=store.value,
        hardware=local_hardware_config(),
        device_name=socket.gethostname(),
        from_cogmote=False,
        store=store,
    )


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
        The run's configuration, from cogmote or local.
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
    session.set_progress_model(config.progress_model)

    animals_map = {
        tag: animal.config.name
        for animal in session.animals.values()
        for tag in animal.config.rfid_tags
    }
    detector_bridge = DetectorBridge(mxbi.detector, animals_map)

    return Game(
        session,
        scene_manager,
        detector_bridge,
        mxbi,
        max_fps=max_fps,
        from_cogmote=config.from_cogmote,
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
