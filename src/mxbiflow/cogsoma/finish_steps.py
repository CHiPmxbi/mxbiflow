"""Where the services' ``finish`` meet: one list of steps for all of them.

``main`` finishes each service it opened by itself, in the order it wants. A service
only does its own steps, in a ``with progress.step(...)`` block. From the end of the game
(:class:`~mxbiflow.cogsoma.Cogmote` opens it) until ``main`` has returned
(:func:`.failures.report_failures` closes it, and opens it for a run that crashed), the
device status is told of every change, so that cogmote shows the list and does not start
the next run before the last service is done. The rig's own screen is told too when
``main`` calls :func:`show_finish_progress`.
"""

from ..gameloop.game import Game
from ..infra.post_processing import SessionSummary, summarize
from ..infra.progress import Progress
from ..ui.run_end_screen import RunEndScreen, run_end_screen
from .active_run import active_run
from .cogmote.device_status import StatusReporter


class FinishSteps:
    """The steps after the run, and who shows them."""

    def __init__(self) -> None:
        self.progress = Progress()
        self.reporter = StatusReporter(self.progress)
        self._screen: RunEndScreen | None = None

    def open_screen(self, game: Game, summary: SessionSummary) -> None:
        self._screen = run_end_screen(game, summary, steps=lambda: self.progress.steps)
        self._screen.show()
        self.progress.on_change(self._screen.show)

    def close(self) -> None:
        """Leave the outcome on an open screen for a moment, then show the device idle,
        or failed when a step failed."""
        if self._screen is not None:
            self._screen.count_down()
            self._screen.close()
        self.reporter.close()

    def close_screen(self) -> None:
        if self._screen is not None:
            self._screen.close()


def open_finish_steps() -> FinishSteps:
    """Open the run's list of steps, which shows the device finishing."""
    finish_steps = FinishSteps()
    active_run().finish_steps = finish_steps
    return finish_steps


def finish_steps() -> FinishSteps:
    """The run's :class:`FinishSteps`, open once the game ended."""
    finish_steps = active_run().finish_steps
    if finish_steps is None:
        raise RuntimeError("the run can only finish after Cogmote(...) and game.play()")
    return finish_steps


def show_finish_progress(game: Game) -> None:
    """Show the summary and the steps of every ``finish`` on the rig's own screen.

    Call it after ``game.play()``, before the first ``finish``. cogmote shows the same
    without it. The screen stays until ``main`` returns and 15 seconds longer; it ignores
    input, since an animal may touch it.
    """
    mxbiflow = game.mxbiflow
    finish_steps().open_screen(game, summarize(mxbiflow.session, mxbiflow.trials))
