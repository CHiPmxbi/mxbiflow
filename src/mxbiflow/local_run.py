"""A local run: the experiment's own configuration (#286, #301, #309).

A local run reads a configuration without a ``cogmote`` section: the
experiment's ``config/run.json``, which the panels write offline (#318), or the
file ``--config`` names. It makes no request to cogmoteGO: no status, trials,
summary, command proxy, CogMatrix, camera, report or notification. A completed
run writes each subject's configuration, the stage, level and own defaults its
next run starts from, back to that file (#307); a crashed run writes nothing.
Trial data goes to the data directory as usual and the rig screen shows the
summary. An invalid file is logged and exits with status 1; a crash is logged
and raised.
"""

import socket
from pathlib import Path

from .bootstrap import RunConfig
from .core.configuration import Configuration
from .core.context import MXBIFlow
from .errors import RunRefused
from .infra.post_processing import run_summary
from .models.session import Session
from .ui.run_end_screen import show_run_end
from .utils.logger import logger


class LocalRun:
    """A run with the configuration in the file ``path``, which keeps its subjects.

    ``uploads_results`` lets the experiment name files to upload, as a run from
    cogmote would; a local run uploads nothing.
    """

    def __init__(
        self, configuration: Configuration, *, path: Path, uploads_results: bool = False
    ) -> None:
        self._configuration = configuration
        self._path = path
        self.config = RunConfig(
            session=configuration.session,
            hardware=configuration.hardware,
            device_name=socket.gethostname(),
            uploads_results=uploads_results,
        )

    def started(self, mxbiflow: MXBIFlow) -> None:
        pass

    def ended(self, mxbiflow: MXBIFlow) -> None:
        """Keep the animals' configurations and show the run's summary."""
        self._keep_subjects(mxbiflow.session)
        screen = mxbiflow.mxbi.screen_size
        show_run_end(
            run_summary(mxbiflow.session, mxbiflow.trials),
            lambda: None,
            size=(screen.width, screen.height),
            fullscreen=mxbiflow.session.fullscreen,
        )

    def _keep_subjects(self, session: Session) -> None:
        kept = self._configuration.session.model_copy(
            update={"subjects": session.subjects()}
        )
        self._configuration.model_copy(update={"session": kept}).write(self._path)

    def refused(self, error: RunRefused) -> None:
        pass

    def crashed(self, error: BaseException) -> None:
        logger.exception("the run crashed")
