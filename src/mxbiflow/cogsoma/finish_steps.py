"""The steps after the run, one list for every service's ``finish``.

:class:`~mxbiflow.cogsoma.Cogmote` holds the run's :class:`FinishSteps`
(``cogmote.steps``), sends them to cogmote and closes them when its ``with`` block ends.
``main`` gives them to the other services it opens; each does only its own steps, in a
``with steps.progress.step(...)`` block. The rig's own screen shows them too when
``main`` calls :func:`show_finish_progress`.
"""

from ..gameloop.game import Game
from ..infra.post_processing import SessionSummary, summarize
from ..infra.progress import Progress
from ..ui.run_end_screen import RunEndScreen, run_end_screen


class FinishSteps:
    """The steps after the run, and the rig's screen that shows them, if open."""

    def __init__(self) -> None:
        self.progress = Progress()
        self._screen: RunEndScreen | None = None

    def open_screen(self, game: Game, summary: SessionSummary) -> None:
        self._screen = run_end_screen(game, summary, steps=lambda: self.progress.steps)
        self._screen.show()
        self.progress.on_change(self._screen.show)

    def close_screen(self, *, count_down: bool) -> None:
        """Close the screen, if open; with ``count_down`` it shows the outcome for a
        moment first."""
        if self._screen is None:
            return
        if count_down:
            self._screen.count_down()
        self._screen.close()
        self._screen = None


def show_finish_progress(game: Game, steps: FinishSteps) -> None:
    """Show the summary and ``steps`` on the rig's own screen.

    Call it after ``game.play()``, before the first ``finish``. cogmote shows the same
    without it. The screen stays until the ``with`` block of ``Cogmote`` ends and 15
    seconds longer; it ignores input, since an animal may touch it.
    """
    mxbiflow = game.mxbiflow
    steps.open_screen(game, summarize(mxbiflow.session, mxbiflow.trials))
