import socket
from collections.abc import Collection
from dataclasses import dataclass

from pymotego import Client

from .core.config_store import ConfigStore
from .core.path import get_config_session_path, get_runtime_state_path
from .driver import MXBI, MXBIModel
from .driver import build_mxbi as build_driver_mxbi
from .gameloop.detector_bridge import DetectorBridge
from .gameloop.game import Game
from .infra.cogmote_config import (
    apply_cogmote_config,
    experiment_config,
    read_cogmote_config,
)
from .infra.hardware_config import (
    cogmote_device_name,
    cogmote_hardware_config,
    local_hardware_config,
)
from .models.animal import Animal, StageState
from .models.session import RuntimeStateStore, Session, SessionConfig, SessionState
from .scene import SceneManager
from .utils.logger import logger


@dataclass(frozen=True)
class RunConfig:
    """Everything a run is configured with, from one source.

    ``local`` runs make no request to cogmoteGO or CogMatrix.
    """

    session: ConfigStore[SessionConfig]
    hardware: MXBIModel
    device_name: str
    local: bool


def cogmote_run_config(
    stages: Collection[str], client: Client | None = None
) -> RunConfig:
    """Return the configuration of a run from cogmote, read from cogmoteGO.

    Raises :class:`~mxbiflow.infra.cogmote_config.CogmoteConfigError` (or its
    :class:`~mxbiflow.infra.hardware_config.HardwareConfigError`) when cogmoteGO
    is unreachable, has no experiment, hardware preset or device name, or sends
    one that cannot start a run, and
    :class:`~mxbiflow.core.config_store.InvalidConfigError` for an invalid
    local session file, which keeps the animals' progress.
    """
    config = read_cogmote_config(client)
    hardware = cogmote_hardware_config(config)
    device_name = cogmote_device_name(config)
    session = apply_cogmote_config(experiment_config(config), stages)
    return RunConfig(
        session=session, hardware=hardware, device_name=device_name, local=False
    )


def local_run_config() -> RunConfig:
    """Return the configuration of a local run: the experiment's own files.

    Raises :class:`~mxbiflow.infra.hardware_config.HardwareConfigError`
    without a usable ``config/mxbi.json``, and
    :class:`~mxbiflow.core.config_store.InvalidConfigError` for an invalid
    session file.
    """
    return RunConfig(
        session=ConfigStore(get_config_session_path(), SessionConfig),
        hardware=local_hardware_config(),
        device_name=socket.gethostname(),
        local=True,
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
        config.session.value,
        config.hardware,
        config_store=config.session,
        device_name=config.device_name,
    )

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
        local=config.local,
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
