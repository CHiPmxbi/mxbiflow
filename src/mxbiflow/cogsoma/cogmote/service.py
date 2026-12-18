"""cogmote, as an experiment's ``main`` uses it.

``main`` opens :class:`Cogmote` in a ``with`` statement. Opening it shows the device
running, reports each trial and takes cogmote's commands while the game loop plays.
:meth:`Cogmote.started` tells systemd that the run started; :meth:`Cogmote.finishing`
shows the device finishing, with the run's summary and the steps after the run;
:meth:`Cogmote.finish` writes the run's session back to cogmote, with each subject where
its next run starts, and sends the report. When the ``with`` block ends the device shows
idle, or failed when a step failed. When it ends with an error the device shows the run
failed, and a crash is reported to the device's subscribers.
"""

import logging
from types import TracebackType
from typing import Self

from pymotego import Run

from ...core.path import get_base_path
from ...errors import RunRefused
from ...gameloop.game import Game
from ...infra.post_processing import summarize
from ...infra.progress import Step
from ...models.session import Session
from ...utils.logger import logger
from ..dto.remote import CogmoteConfig
from ..finish_steps import FinishSteps
from ..local_database import update_local_database
from ..manifest import experiment_name
from ..systemd import notify_ready
from .crash_report import send_crash_report
from .device_status import CogmoteStatus, StatusReporter
from .remote_control import RemoteControl
from .session_report import build_session_report, send_session_report
from .trial_publisher import TrialPublisher, clear_trials

WRITE_BACK = Step("write_back", "Save the configuration in cogmote")
SEND_REPORT = Step("send_report", "Send the report")
RUN = Step("run", "run")
"""The run itself, failed when the ``with`` block ends with an error."""


class Cogmote:
    """Reports the run ``game`` is about to play to cogmote.

    Raises :class:`~mxbiflow.errors.RunRefused` when cogmoteGO does not take the run
    start. The run's animals and experimenter go to the rig's ``db.json``.

    :attr:`steps` are the steps after the run, which ``main`` gives to the other
    services it opens.
    """

    def __init__(self, game: Game, config: CogmoteConfig) -> None:
        self._game = game
        self._config = config
        self._finished = False
        self.steps = FinishSteps()
        self._reporter: StatusReporter | None = None
        # pymoteGO logs the connection of the command proxy: into the same log, as far
        # as ours.
        logging.getLogger("pymotego").setLevel(logger.getEffectiveLevel())
        self._status = CogmoteStatus()
        clear_trials()
        self._status.show_running(game.session)
        self._status.clear_summary()
        session = game.session.config
        update_local_database(
            animals={s.name: s.rfid_tag for s in session.subjects},
            experimenter=session.experimenter,
        )
        game.mxbiflow.set_trial_publisher(TrialPublisher(game.session))
        game.set_remote_control(RemoteControl(game.commands))

    @property
    def session(self) -> Session:
        return self._game.session

    @property
    def device_name(self) -> str:
        return self._config.device_name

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
        failed. A block that ends without an error but without :meth:`finish` raises."""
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
        self.steps.close_window(count_down=True)
        self._report_steps().close()

    def started(self) -> None:
        """Tell systemd that the run started; call it right before ``game.play()``."""
        notify_ready()

    def finishing(self) -> None:
        """Show the device finishing, with the run's summary and, from now on, every
        change of :attr:`steps`; call it right after ``game.play()``."""
        mxbiflow = self._game.mxbiflow
        self._status.publish_summary(summarize(mxbiflow.session, mxbiflow.trials))
        self._report_steps()

    def _report_steps(self) -> StatusReporter:
        if self._reporter is None:
            self._reporter = StatusReporter(self.steps.progress)
        return self._reporter

    def _fail(self, error: BaseException) -> None:
        """Show the run failed for ``error``; its data stays on the rig."""
        if isinstance(error, RunRefused):
            reason = str(error)
        else:
            send_crash_report(error, self.session, device_name=self.device_name)
            reason = "the run crashed; see the crash report"
        self.steps.close_window(count_down=False)
        progress = self.steps.progress
        progress.add([RUN])
        progress.fail([RUN], reason)
        try:
            if self.session.start_at is not None and self.session.end_at is None:
                self.session.end()
        except Exception:  # noqa: BLE001 - the failure is already shown
            logger.exception("cannot end the session of the failed run")
        finally:
            self._report_steps().close()

    def finish(self) -> None:
        """Write the session back with each subject where its next run starts, then send
        the session report if the configuration asks for it.

        A failed step does not stop the next one, nor the other services.
        """
        if self._reporter is None:
            raise RuntimeError("call cogmote.finishing() before cogmote.finish()")
        progress = self.steps.progress
        with progress.step(WRITE_BACK):
            self._write_back()
        if self._config.send_report:
            with progress.step(SEND_REPORT):
                progress.done(SEND_REPORT, url=self._send_report())
        self._finished = True

    def _write_back(self) -> None:
        session = self.session.config.model_copy(
            update={"subjects": self.session.subjects()}
        )
        with Run() as run:
            run.write_back(
                configuration_id=self._config.configuration_id,
                revision=self._config.revision,
                session=session.model_dump(mode="json"),
            )

    def _send_report(self) -> str:
        mxbiflow = self._game.mxbiflow
        report = build_session_report(
            mxbiflow.session,
            mxbiflow.trials,
            experiment_name(get_base_path()),
            device_name=self.device_name,
        )
        return send_session_report(report)
