"""Build a run from its configuration, whatever the configuration's source (#301, #309).

A run's source, local (:class:`~mxbiflow.local_run.LocalRun`) or cogmote
(:class:`~mxbiflow.cogsoma.run.CogmoteRun`), is a :class:`Run`: it holds the
:class:`RunConfig` and does what happens around the game loop.
:func:`~mxbiflow.run.run_experiment` plays every run through the same stages
and builds the game loop with :func:`init_gameloop`; the game loop never learns
where its configuration came from.
"""

from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from typing import Protocol

from .commands import CommandRegistry
from .core.context import MXBIFlow, TrialPublisher
from .core.path import get_runtime_state_path
from .driver import MXBI, MXBIModel
from .driver import build_mxbi as build_driver_mxbi
from .errors import RunRefused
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

    ``uploads_results`` lets the experiment name files to upload
    with the run's results. ``trial_publisher`` and ``remote_control`` build
    the optional parts of the run: one reports each trial, the other runs
    commands from outside the rig; a run without them does neither.
    """

    session: SessionConfig
    hardware: MXBIModel
    device_name: str
    uploads_results: bool = False
    trial_publisher: Callable[[Session], TrialPublisher] | None = None
    remote_control: Callable[[CommandRegistry], RemoteControl] | None = None


class Run(Protocol):
    """One run's source and what it does around the game loop (#309).

    :func:`~mxbiflow.run.run_experiment` builds the game loop from
    :attr:`config`, then calls :meth:`started`, plays, and calls :meth:`ended`. A
    :class:`~mxbiflow.errors.RunRefused` raised by any of them goes to
    :meth:`refused` and exits with status 1; any other exception, Ctrl+C
    (:class:`KeyboardInterrupt`) among them, goes to :meth:`crashed` and is
    raised again.
    """

    @property
    def config(self) -> RunConfig: ...

    def started(self, mxbiflow: MXBIFlow) -> None:
        """Do what the run needs before its game loop plays."""
        ...

    def ended(self, mxbiflow: MXBIFlow) -> None:
        """Finish the run after its game loop quits."""
        ...

    def refused(self, error: RunRefused) -> None:
        """Report that the run did not start."""
        ...

    def crashed(self, error: BaseException) -> None:
        """Report a crash and keep what the run recorded so far."""
        ...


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

    animals_map = {animal.rfid_tag: animal.name for animal in session.animals.values()}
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
    device_name: str = "mxbi",
) -> Session:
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
        device_name=device_name,
    )
    session.set_session_store(store)

    return session
