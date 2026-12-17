"""What the services' ``finish`` share: one screen and one device status.

``main`` finishes each service it opened by itself, in the order it wants. The rig
screen and cogmote show their steps as one list, from the first ``finish`` until
``main`` has returned (:func:`.failures.report_failures` closes it).
"""

from collections.abc import Sequence

from ..gameloop.game import Game
from ..infra.post_processing import run_summary
from ..ui.run_end_screen import run_end_screen
from ..utils.logger import logger
from .active_run import active_run
from .report.run_end import FinishStep, RunEnd


class Finishing:
    """The steps after the run ``game`` played."""

    def __init__(self, game: Game) -> None:
        flow = game.mxbiflow
        self.summary = run_summary(flow.session, flow.trials)
        self.run_end = RunEnd()
        self._screen = run_end_screen(
            game, self.summary, steps=lambda: self.run_end.steps
        )

    def run(self, *steps: FinishStep) -> None:
        """Run ``steps`` in order. A failed step does not stop the next ones."""
        self.run_end.add(name for step in steps for name in step.names)
        self._screen.run(lambda: run_steps(steps, self.run_end))

    def close(self) -> None:
        """Leave the outcome on the screen for a moment, then show the device idle,
        or failed when a step failed."""
        self._screen.count_down()
        self._screen.close()
        self.run_end.close()

    def close_screen(self) -> None:
        self._screen.close()


def finishing(game: Game) -> Finishing:
    """The run's :class:`Finishing`, opened by the first service that finishes."""
    run = active_run()
    if run.finishing is None:
        run.finishing = Finishing(game)
    return run.finishing


def run_steps(steps: Sequence[FinishStep], run_end: RunEnd) -> None:
    for step in steps:
        try:
            step.run(run_end)
        except Exception as error:  # noqa: BLE001 - shown as a failed step
            logger.exception("a step after the run failed: %s", ", ".join(step.names))
            run_end.fail(step.names, str(error) or type(error).__name__, retry=False)
