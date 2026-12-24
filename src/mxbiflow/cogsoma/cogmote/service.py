"""cogmote, as an experiment's ``main`` uses it.

``main`` opens ``Cogmote`` in a ``with`` statement. Opening it shows the device
running. ``main`` gives ``Cogmote.trial_publisher`` and
``Cogmote.remote_control`` to ``game.play()``: the first sends each trial to cogmote,
the second takes cogmote's commands.
``Cogmote.started`` prepares the run for readiness; ``Cogmote.finishing``
shows the device finishing, with the run's summary and the steps after the run;
``Cogmote.finish`` writes the run's session back to cogmote, with each subject where
its next run starts, and sends the report. When the ``with`` block ends the device shows
idle, or failed when a step failed. When it ends with an error the device shows the run
failed, and a crash is reported to the device's subscribers.
"""

import logging
import tomllib
from pathlib import Path
from types import TracebackType
from typing import Self

from pymotego import Run

from ...core.path import get_base_path
from ...errors import DeviceFailed, RunRefused
from ...gameloop.game import Game
from ...infra.post_processing import summarize
from ...infra.progress import Progress, Step
from ...models.session import Session
from ...utils.logger import logger
from ..dto.remote import CogmoteConfig
from ..local_database import update_local_database
from .crash_report import send_crash_report
from .device_status import CogmoteStatus, StatusReporter
from .remote_control import RemoteControl
from .session_report import build_session_report, send_session_report
from .trial_publisher import TrialPublisher

WRITE_BACK = Step("write_back", "Save the configuration in cogmote")
SEND_REPORT = Step("send_report", "Send the report")
RUN = Step("run", "run")
"""The run itself, failed when the ``with`` block ends with an error."""


class Cogmote:
    """Reports the run ``game`` is about to play to cogmote.

    Raises ``RunRefused`` when cogmoteGO does not take the run
    start. The run's animals and experimenter go to the rig's ``db.json``.

    ``progress`` holds the steps after the run, of every service ``main`` gives it to;
    cogmote shows them from ``finishing`` on.
    """

    def __init__(
        self, game: Game, config: CogmoteConfig | None, progress: Progress
    ) -> None:
        self._game = game
        self._config = config
        self._progress = progress
        self._finished = False
        self._reporter: StatusReporter | None = None
        # pymoteGO logs the connection of the command proxy: into the same log, as far
        # as ours.
        logging.getLogger("pymotego").setLevel(logger.getEffectiveLevel())
        self._status = CogmoteStatus()
        self._status.show_running(game.session)
        session = game.session.config
        update_local_database(
            animals={s.name: s.rfid_tag for s in session.subjects},
            experimenter=session.experimenter,
        )
        self.trial_publisher = TrialPublisher(game.session)
        self.remote_control = RemoteControl(game.commands)

    @property
    def session(self) -> Session:
        return self._game.session

    @property
    def device_name(self) -> str:
        return self._config.device_name if self._config else "local"

    @property
    def finished(self) -> bool:
        return self._finished

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        """Show the device idle, or failed when a step failed; after an error, the run
        failed. A block that ends without an error but without ``finish`` raises."""
        self._disconnect()
        self._status.clear_summary()
        if error is None and not self._finished:
            unfinished = RuntimeError(
                "main opened Cogmote but did not call cogmote.finish() after the run: "
                "the session was not written back to cogmote"
            )
            self._fail(unfinished)
            raise unfinished
        if error is not None:
            self._fail(error)
            return
        self._report_steps().close()

    def started(self) -> None:
        """Prepare the run for readiness; call it right before ``game.play()``."""
        self.remote_control.connect()
        self._game.accept()

    def finishing(self) -> None:
        """Show the device finishing, with the run's summary and, from now on, every
        change of the steps after the run; call it right after ``game.play()``."""
        self._disconnect()
        mxbiflow = self._game.mxbiflow
        self._status.publish_summary(summarize(mxbiflow.session, mxbiflow.trials))
        self._report_steps()

    def _disconnect(self) -> None:
        """Stop taking commands and send the last trials; a second call does nothing."""
        self.remote_control.close()
        self.trial_publisher.close()

    def _report_steps(self) -> StatusReporter:
        if self._reporter is None:
            self._reporter = StatusReporter(self._progress)
        return self._reporter

    def _fail(self, error: BaseException) -> None:
        """Show the run failed for ``error``; its data stays on the rig."""
        if isinstance(error, RunRefused):
            reason = str(error)
        else:
            send_crash_report(error, self.session, device_name=self.device_name)
            reason = (
                str(error)
                if isinstance(error, DeviceFailed)
                else "the run crashed; see the crash report"
            )
        progress = self._progress
        progress.add([RUN])
        progress.fail([RUN], reason)
        self._report_steps().close()

    def finish(self) -> None:
        """Write the session back with each subject where its next run starts, then send
        the session report if the configuration asks for it.

        A failed step does not stop the next one, nor the other services.
        """
        if self._reporter is None:
            raise RuntimeError("call cogmote.finishing() before cogmote.finish()")
        progress = self._progress
        if self._config is not None:
            with progress.step(WRITE_BACK):
                self._write_back()
        if self.session.config.send_report:
            with progress.step(SEND_REPORT):
                progress.done(
                    SEND_REPORT, url=send_report(self._game, self.device_name)
                )
        self._finished = True

    def _write_back(self) -> None:
        assert self._config is not None
        session = self.session.config.model_copy(
            update={"subjects": self.session.subjects()}
        )
        with Run() as run:
            run.write_back(
                configuration_id=self._config.configuration_id,
                revision=self._config.revision,
                configuration=session.model_dump_json(),
            )


def experiment_name(base_path: Path) -> str:
    with (base_path / "pyproject.toml").open("rb") as project:
        return str(tomllib.load(project)["project"]["name"])


def send_report(game: Game, device_name: str) -> str:
    report = build_session_report(
        game.session,
        game.mxbiflow.trials,
        experiment_name(get_base_path()),
        device_name=device_name,
    )
    return send_session_report(report)
