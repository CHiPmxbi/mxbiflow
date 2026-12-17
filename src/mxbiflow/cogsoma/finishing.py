"""Where the services' ``finish`` meet: one list of steps for all of them.

``main`` finishes each service it opened by itself, in the order it wants. A service
only updates the steps of its own tasks. From the end of the game
(:class:`.cogmote.Cogmote` opens it) until ``main`` has returned
(:func:`.failures.report_failures` closes it), the device status mirrors the list, so
that cogmote shows it and does not start the next run before the last service is done.
The rig's own screen shows it only when ``main`` calls :func:`show_finish_progress`.
"""

from collections.abc import Callable, Sequence
from dataclasses import dataclass

from ..gameloop.game import Game
from ..infra.post_processing import run_summary
from ..infra.progress import Progress, Step
from ..ui.run_end_screen import RunEndScreen, run_end_screen
from ..utils.logger import logger
from .active_run import active_run
from .report.run_end import StatusReporter


@dataclass(frozen=True)
class FinishTask:
    """A part of a service's ``finish``, shown as ``steps``.

    ``run`` starts them and marks them done; when it raises, those left are failed and
    the next task still runs.
    """

    steps: tuple[Step, ...]
    run: Callable[[Progress], None]


class Finishing:
    """What happens after the run ``game`` played."""

    def __init__(self, game: Game) -> None:
        flow = game.mxbiflow
        self.summary = run_summary(flow.session, flow.trials)
        self.progress = Progress()
        self.reporter = StatusReporter(self.progress)
        self._screen: RunEndScreen | None = None

    def open_screen(self, game: Game) -> None:
        self._screen = run_end_screen(
            game, self.summary, steps=lambda: self.progress.steps
        )
        self._screen.show()

    def run(self, *tasks: FinishTask) -> None:
        """Run ``tasks`` in order. A failed one does not stop the next ones."""
        self.progress.add(step for task in tasks for step in task.steps)
        if self._screen is None:
            run_tasks(tasks, self.progress)
        else:
            self._screen.run(lambda: run_tasks(tasks, self.progress))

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


def finishing() -> Finishing:
    """The run's :class:`Finishing`, open once the game ended."""
    opened = active_run().finishing
    if opened is None:
        raise RuntimeError("the run can only finish after Cogmote(...) and game.play()")
    return opened


def show_finish_progress(game: Game) -> None:
    """Show the summary and the steps of every ``finish`` on the rig's own screen.

    Call it after ``game.play()``, before the first ``finish``. cogmote shows the same
    without it. The screen stays until ``main`` returns and 15 seconds longer; it ignores
    input, since an animal may touch it.
    """
    finishing().open_screen(game)


def run_tasks(tasks: Sequence[FinishTask], progress: Progress) -> None:
    for task in tasks:
        try:
            task.run(progress)
        except Exception as error:  # noqa: BLE001 - shown as a failed step
            logger.exception(
                "a step after the run failed: %s", ", ".join(s.name for s in task.steps)
            )
            progress.fail(task.steps, str(error) or type(error).__name__)
