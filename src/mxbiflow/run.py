"""Run an experiment: dispatch to the launch adapter of the run's source (#286, #301).

``--from-cogmote`` picks the configuration source once. The cogmote adapter
(:mod:`mxbiflow.cogsoma.run`) and the local one (:mod:`mxbiflow.local_run`)
each build the run's configuration and pass it to the same builder
(:func:`mxbiflow.bootstrap.init_gameloop`).
"""

import json
from collections.abc import Sequence
from dataclasses import dataclass

from cyclopts import App, Parameter

from .cogsoma.archive.cogmatrix_sync import CogMatrixSync
from .cogsoma.config.manifest import describe
from .cogsoma.dto.cogmatrix import CogMatrixSession
from .cogsoma.run import run_from_cogmote
from .core.path import get_base_path
from .local_run import run_locally
from .models.progress import Progress
from .scene import SceneManager


@Parameter(name="*")
@dataclass(frozen=True, kw_only=True)
class RunFlags:
    """The command-line flags of a run."""

    from_cogmote: bool = False
    """Run from cogmote: take the whole configuration from cogmoteGO, without the wizard."""

    describe: bool = False
    """Print the experiment manifest as JSON and exit, without a run."""

    def argv(self) -> list[str]:
        return [
            flag
            for flag, on in (
                ("--from-cogmote", self.from_cogmote),
                ("--describe", self.describe),
            )
            if on
        ]


NO_FLAGS = RunFlags()
"""A run with no flags: a local run through the wizard."""


def _parse_flags(argv: Sequence[str] | None) -> RunFlags | None:
    """Return the flags in ``argv``, or ``None`` when it only asked for ``--help``."""
    app = App(
        help="Run the experiment.",
        version_flags=[],
        default_parameter=Parameter(negative=()),
        result_action="return_value",
    )

    @app.default
    def parse(flags: RunFlags = NO_FLAGS) -> RunFlags:
        return flags

    return app(argv)


def run_experiment(
    scene_manager: SceneManager,
    *,
    argv: Sequence[str] | None = None,
    max_fps: int = 60,
    cogmatrix: CogMatrixSync | None = None,
    progress_model: type[Progress] = Progress,
    cogmatrix_session: CogMatrixSession | None = None,
) -> None:
    """Configure, play and report one run; one process run is one session.

    A run has one source of configuration, picked here once (#286):

    - With ``--from-cogmote`` (in ``argv``, default ``sys.argv[1:]``) the
      experiment and the hardware come only from cogmoteGO, and the run is
      reported to cogmote and recorded in CogMatrix
      (:func:`~mxbiflow.cogsoma.run.run_from_cogmote`). Each subject starts
      from the progress cogmote sent, validated with ``progress_model`` (a
      subclass of :class:`~mxbiflow.models.Progress` for an experiment with
      its own progress fields).
    - Without it the run is local: the wizard and the experiment's own files
      only, with no request to cogmoteGO
      (:func:`~mxbiflow.local_run.run_locally`).

    The experiment declares whether a run is recorded in CogMatrix (#290):
    with ``cogmatrix_session`` (a :class:`~mxbiflow.cogsoma.dto.cogmatrix.CogMatrixSession`)
    a run from cogmote creates a CogMatrix session and uploads the files the
    experiment names (``DataLogger(upload=True)``, ``MXBIFlow.upload_file``).
    Without it, the default, naming a file to upload raises, in either run.
    ``cogmatrix`` replaces the run's :class:`CogMatrixSync`, for tests.

    ``--describe`` prints the experiment manifest (:mod:`mxbiflow.cogsoma.config.manifest`)
    and returns without a window, hardware or run.
    """
    flags = _parse_flags(argv)
    if flags is None:
        return
    if flags.describe:
        print(
            json.dumps(
                describe(scene_manager, get_base_path(), progress_model), indent=2
            )
        )
        return
    if flags.from_cogmote:
        run_from_cogmote(
            scene_manager,
            max_fps=max_fps,
            cogmatrix=cogmatrix or CogMatrixSync(),
            progress_model=progress_model,
            cogmatrix_session=cogmatrix_session,
        )
    else:
        run_locally(
            scene_manager,
            max_fps=max_fps,
            uploads_results=cogmatrix_session is not None,
        )
