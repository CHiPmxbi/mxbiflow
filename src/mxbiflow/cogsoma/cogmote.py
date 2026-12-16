"""cogmote, as an experiment's ``main`` uses it (#350).

Opening :class:`Cogmote` shows the device running, reports each trial and takes
cogmote's commands while the game loop plays. After it,
:meth:`Cogmote.finish` runs the steps ``main`` lists and then shows the device
idle, or failed when one of them failed.
"""

from collections.abc import Sequence

from ..core.path import get_base_path
from ..gameloop.game import Game
from ..infra.post_processing import run_summary
from ..ui.run_end_screen import show_run_end
from ..utils.logger import logger
from ..utils.systemd import notify_ready
from .active_run import active_run
from .config.cogmote_config import subject_ids
from .config.local_database import update_local_database
from .config.manifest import experiment_name
from .config.subject_configs import SubjectWriteBack
from .dto.remote import CogmoteConfig
from .live.remote_control import RemoteControl
from .live.trial_status import TrialPublisher, clear_trials
from .report.run_end import CogmoteStatus, FinishStep, RunEnd, RunEndStep
from .report.session_report import build_session_report, deliver_session_report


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
        self._status = CogmoteStatus()
        self._write_back = SubjectWriteBack(
            configuration_id=config.configuration_id,
            subject_ids=subject_ids(game.session.config),
        )
        clear_trials()
        self._status.run_started(game.session)
        session = game.session.config
        update_local_database(
            animals={s.name: s.rfid_tag for s in session.subjects},
            experimenter=session.experimenter,
        )
        active_run().cogmote = self
        game.mxbiflow.set_trial_publisher(TrialPublisher(game.session))
        game.set_remote_control(RemoteControl(game.commands))
        game.on_start(self._started)

    @property
    def game(self) -> Game:
        return self._game

    @property
    def device_name(self) -> str:
        return self._config.device_name

    @property
    def finished(self) -> bool:
        return self._finished

    def _started(self) -> None:
        notify_ready()
        active_run().ready = True

    def write_back(self) -> FinishStep:
        """Save where each subject's next run starts, and its own defaults (#307)."""

        def run(run_end: RunEnd) -> None:
            run_end.start(RunEndStep.WRITE_BACK)
            self._write_back.send(self._write_back.configs(self._game.session))
            run_end.done(RunEndStep.WRITE_BACK)

        return FinishStep((RunEndStep.WRITE_BACK,), run)

    def send_report(self) -> FinishStep:
        """Send the session report, if the configuration asks for it."""
        if not self._config.send_report:
            return FinishStep((), lambda _: None)

        def run(run_end: RunEnd) -> None:
            run_end.start(RunEndStep.SEND_REPORT)
            flow = self._game.mxbiflow
            report = build_session_report(
                flow.session,
                flow.trials,
                experiment_name(get_base_path()),
                device_name=self.device_name,
            )
            run_end.done(RunEndStep.SEND_REPORT, url=deliver_session_report(report))

        return FinishStep((RunEndStep.SEND_REPORT,), run)

    def finish(self, steps: Sequence[FinishStep]) -> None:
        """Run ``steps`` in order, shown on the rig screen and in cogmote.

        A failed step does not stop the next ones.
        """
        flow = self._game.mxbiflow
        summary = run_summary(flow.session, flow.trials)
        self._status.publish_summary(summary)
        run_end = RunEnd([name for step in steps for name in step.names])
        screen = flow.mxbi.screen_size
        show_run_end(
            summary,
            lambda: run_steps(steps, run_end),
            steps=lambda: run_end.steps,
            size=(screen.width, screen.height),
            fullscreen=flow.session.fullscreen,
        )
        run_end.close()
        self._finished = True


def run_steps(steps: Sequence[FinishStep], run_end: RunEnd) -> None:
    for step in steps:
        try:
            step.run(run_end)
        except Exception as error:  # noqa: BLE001 - shown as a failed step
            logger.exception("a step after the run failed: %s", ", ".join(step.names))
            run_end.fail(step.names, str(error) or type(error).__name__, retry=False)
