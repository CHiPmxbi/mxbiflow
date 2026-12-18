"""cogmote, as an experiment's ``main`` uses it.

Opening :class:`Cogmote` shows the device running, reports each trial and takes
cogmote's commands while the game loop plays. When that ends, the device shows the run
finishing; :meth:`Cogmote.finish` then writes the run's session back to cogmote, with
each subject where its next run starts, and sends the report. The device shows idle, or failed when a step failed, once ``main`` has
returned.
"""

import logging

from pymotego import Run

from ...core.path import get_base_path
from ...gameloop.game import Game
from ...infra.post_processing import summarize
from ...infra.progress import Step
from ...models.session import Session
from ...utils.logger import logger
from ..active_run import active_run
from ..dto.remote import CogmoteConfig
from ..finish_steps import finish_steps, open_finish_steps
from ..local_database import update_local_database
from ..manifest import experiment_name
from ..systemd import notify_ready
from .device_status import CogmoteStatus
from .remote_control import RemoteControl
from .session_report import build_session_report, send_session_report
from .trial_publisher import TrialPublisher, clear_trials

WRITE_BACK = Step("write_back", "Save the configuration in cogmote")
SEND_REPORT = Step("send_report", "Send the report")


class Cogmote:
    """Reports the run ``game`` is about to play to cogmote.

    Raises :class:`~mxbiflow.errors.RunRefused` when cogmoteGO does not take the run
    start. The run's animals and experimenter go to the rig's ``db.json``.
    """

    def __init__(self, game: Game, config: CogmoteConfig) -> None:
        self._game = game
        self._config = config
        self._finished = False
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
        active_run().cogmote = self
        game.mxbiflow.set_trial_publisher(TrialPublisher(game.session))
        game.set_remote_control(RemoteControl(game.commands))
        game.on_start(self._started)
        game.on_end(self._ended)

    @property
    def session(self) -> Session:
        return self._game.session

    @property
    def device_name(self) -> str:
        return self._config.device_name

    @property
    def finished(self) -> bool:
        return self._finished

    def _started(self) -> None:
        notify_ready()
        active_run().ready = True

    def _ended(self) -> None:
        open_finish_steps()
        mxbiflow = self._game.mxbiflow
        self._status.publish_summary(summarize(mxbiflow.session, mxbiflow.trials))

    def finish(self) -> None:
        """Write the session back with each subject where its next run starts, then send
        the session report if the configuration asks for it.

        A failed step does not stop the next one, nor the other services.
        """
        progress = finish_steps().progress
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
