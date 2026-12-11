"""A local run: the wizard and the experiment's own files (#286, #301).

The local launch adapter reads ``db.json``, ``config/session.json`` and
``config/mxbi.json`` through the wizard, and makes no request to cogmoteGO: no
status, trials, summary, command proxy, CogMatrix, camera, report or
notification. A completed run writes each animal's configuration, the stage,
level and own defaults its next run starts from, back to
``config/session.json`` (#307); a crashed run writes nothing. Trial data goes to the data directory as usual and the rig screen
shows the summary. An invalid file is logged and exits with status 1; a crash
is logged and raised.
"""

import signal
import socket

from .bootstrap import RunConfig, init_gameloop
from .core.config_store import ConfigStore, InvalidConfigError
from .core.context import get_mxbiflow
from .core.path import get_config_session_path
from .infra.hardware_config import HardwareConfigError, local_hardware_config
from .infra.post_processing import run_summary
from .models.session import SessionConfig
from .scene import SceneManager
from .ui import run_wizard
from .ui.run_end_screen import show_run_end
from .utils.logger import logger


def local_run_config(*, uploads_results: bool = False) -> RunConfig:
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
        store=store,
        uploads_results=uploads_results,
    )


def run_locally(
    scene_manager: SceneManager, *, max_fps: int, uploads_results: bool
) -> None:
    """Configure the run through the wizard, play it and show its summary.

    ``uploads_results`` lets the experiment name files to upload, as a run from
    cogmote would; a local run uploads nothing.
    """
    try:
        if not run_wizard(scene_manager):
            return
        config = local_run_config(uploads_results=uploads_results)
        game = init_gameloop(scene_manager, config, max_fps)
        signal.signal(signal.SIGTERM, lambda *_: game.request_quit())
        game.play()
        mxbiflow = get_mxbiflow()
        mxbiflow.session.save_animal_configs()
        screen = mxbiflow.mxbi.screen_size
        show_run_end(
            run_summary(mxbiflow.session, mxbiflow.trials),
            lambda: None,
            size=(screen.width, screen.height),
            fullscreen=mxbiflow.session.fullscreen,
        )
    except (InvalidConfigError, HardwareConfigError) as error:
        logger.error("run not started: %s", error)
        raise SystemExit(1) from error
    except Exception:
        logger.exception("the run crashed")
        raise
