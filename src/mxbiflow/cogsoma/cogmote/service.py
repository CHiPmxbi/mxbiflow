"""cogmote, as an experiment's ``main`` uses it (#350).

Opening :class:`Cogmote` shows the device running, reports each trial and takes
cogmote's commands while the game loop plays. When that ends, the device
shows the run finishing;
:meth:`Cogmote.finish` then saves the subjects' progress in cogmote and sends the report.
The device shows idle, or failed when a step failed, once ``main`` has returned.
"""

import logging

from ...core.path import get_base_path
from ...gameloop.game import Game
from ...infra.post_processing import run_summary
from ...infra.progress import Step
from ...models.session import Session
from ...utils.logger import logger
from ...utils.systemd import notify_ready
from ..active_run import active_run
from ..dto.remote import CogmoteConfig
from ..finishing import finishing, open_finishing
from ..local_database import update_local_database
from ..manifest import experiment_name
from ..subject_ids import subject_ids
from .device_status import CogmoteStatus
from .remote_control import RemoteControl
from .session_report import build_session_report, send_session_report
from .subject_configs import SubjectWriteBack
from .trial_publisher import TrialPublisher, clear_trials

WRITE_BACK = Step("write_back", "Save the subjects' configurations in cogmote")
SEND_REPORT = Step("send_report", "Send the report")


class Cogmote:
    """Reports the run ``game`` is about to play to cogmote.

    Raises :class:`~mxbiflow.errors.RunRefused` when cogmoteGO does not take the
    run start, since cogmote would neither show the run nor lock its
    configuration, and when a subject has no ID to write back to. The run's animals
    and experimenter go to the rig's ``db.json``.
    """

    def __init__(self, game: Game, config: CogmoteConfig) -> None:
        self._game = game
        self._config = config
        self._finished = False
        # pymoteGO logs the connection of the command proxy: into the same log, as far
        # as ours.
        logging.getLogger("pymotego").setLevel(logger.getEffectiveLevel())
        self._status = CogmoteStatus()
        self._write_back = SubjectWriteBack(
            configuration_id=config.configuration_id,
            subject_ids=subject_ids(game.session.config),
        )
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
        open_finishing()
        flow = self._game.mxbiflow
        self._status.publish_summary(run_summary(flow.session, flow.trials))

    def finish(self) -> None:
        """Save where each subject's next run starts (#307), then send the session
        report if the configuration asks for it.

        A failed step does not stop the next one, nor the other services.
        """
        progress = finishing().progress
        with progress.step(WRITE_BACK):
            self._write_back.send(self._write_back.configs(self.session))
        if self._config.send_report:
            with progress.step(SEND_REPORT):
                progress.done(SEND_REPORT, url=self._send_report())
        self._finished = True

    def _send_report(self) -> str:
        flow = self._game.mxbiflow
        report = build_session_report(
            flow.session,
            flow.trials,
            experiment_name(get_base_path()),
            device_name=self.device_name,
        )
        return send_session_report(report)
