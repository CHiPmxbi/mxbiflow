"""A local run: the wizard and the experiment's own files (#286, #301, #309).

A local run reads ``db.json``, ``config/session.json`` and
``config/mxbi.json`` through the wizard, and makes no request to cogmoteGO: no
status, trials, summary, command proxy, CogMatrix, camera, report or
notification. A completed run writes each animal's configuration, the stage,
level and own defaults its next run starts from, back to
``config/session.json`` (#307); a crashed run writes nothing. Trial data goes to the data directory as usual and the rig screen
shows the summary. An invalid file is logged and exits with status 1; a crash
is logged and raised.
"""

import socket

from .bootstrap import RunConfig
from .core.config_store import ConfigStore
from .core.context import MXBIFlow
from .core.path import get_config_session_path
from .errors import RunRefused
from .infra.hardware_config import local_hardware_config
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


class LocalRun:
    """A run started by hand: the wizard and the experiment's own files.

    ``uploads_results`` lets the experiment name files to upload, as a run from
    cogmote would; a local run uploads nothing.
    """

    def __init__(self, scene_manager: SceneManager, *, uploads_results: bool) -> None:
        self._scene_manager = scene_manager
        self._uploads_results = uploads_results

    def configure(self) -> RunConfig | None:
        """Return the configuration chosen in the wizard; ``None`` when it is closed."""
        if not run_wizard(self._scene_manager):
            return None
        return local_run_config(uploads_results=self._uploads_results)

    def started(self, mxbiflow: MXBIFlow) -> None:
        pass

    def ended(self, mxbiflow: MXBIFlow) -> None:
        """Keep the animals' configurations and show the run's summary."""
        mxbiflow.session.save_animal_configs()
        screen = mxbiflow.mxbi.screen_size
        show_run_end(
            run_summary(mxbiflow.session, mxbiflow.trials),
            lambda: None,
            size=(screen.width, screen.height),
            fullscreen=mxbiflow.session.fullscreen,
        )

    def refused(self, error: RunRefused) -> None:
        pass

    def crashed(self, error: BaseException) -> None:
        logger.exception("the run crashed")
