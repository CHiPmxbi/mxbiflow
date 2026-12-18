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
from ..ui.run_end_window import RunEndWindow, open_run_end_window


class FinishSteps:
    """The steps after the run, and the window on the rig that shows them, if open."""

    def __init__(self) -> None:
        self.progress = Progress()
        self._window: RunEndWindow | None = None

    def open_window(self, game: Game, summary: SessionSummary) -> None:
        self._window = open_run_end_window(
            game, summary, steps=lambda: self.progress.steps
        )
        self._window.show()
        self.progress.on_change(self._window.show)

    def close_window(self, *, count_down: bool) -> None:
        """Close the window, if open; with ``count_down`` it shows the outcome for a
        moment first."""
        if self._window is None:
            return
        if count_down:
            self._window.count_down()
        self._window.close()
        self._window = None


def show_finish_progress(game: Game, steps: FinishSteps) -> None:
    """Show the summary and ``steps`` on the rig's own screen.

    Call it after ``game.play()``, before the first ``finish``. cogmote shows the same
    without it. The window stays until the ``with`` block of ``Cogmote`` ends and 15
    seconds longer; it ignores input, since an animal may touch it.
    """
    mxbiflow = game.mxbiflow
    steps.open_window(game, summarize(mxbiflow.session, mxbiflow.trials))
