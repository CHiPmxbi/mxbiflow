"""Run an experiment: every run goes through the same stages (#286, #301, #309).

``--from-cogmote``, or the operator's sign-in in the panels of a run started
by hand, picks the run's source once: :class:`~mxbiflow.cogsoma.run.CogmoteRun`
or :class:`~mxbiflow.local_run.LocalRun`, each a :class:`~mxbiflow.bootstrap.Run`.
:func:`run_experiment` then configures, builds the game loop
(:func:`~mxbiflow.bootstrap.init_gameloop`), starts, plays and ends the run,
and hands a refusal or a crash to the source.
"""

import json
import signal
from collections.abc import Sequence
from dataclasses import dataclass

from cyclopts import App, Parameter

from .bootstrap import Run, init_gameloop
from .cogsoma.archive.cogmatrix_sync import CogMatrixSync
from .cogsoma.config.manifest import describe
from .cogsoma.dto.cogmatrix import CogMatrixSession
from .cogsoma.rig import Source, run_rig_wizard
from .cogsoma.run import CogmoteRun
from .core.context import get_mxbiflow
from .core.path import get_base_path
from .errors import RunRefused
from .local_run import LocalRun
from .scene import SceneManager
from .utils.logger import logger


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
    cogmatrix_session: CogMatrixSession | None = None,
) -> None:
    """Configure, play and report one run; one process run is one session.

    A run has one source of configuration, picked here once (#286):

    - With ``--from-cogmote`` (in ``argv``, default ``sys.argv[1:]``) the
      experiment and the hardware come only from cogmoteGO, and the run is
      reported to cogmote and recorded in CogMatrix
      (:class:`~mxbiflow.cogsoma.run.CogmoteRun`). Each subject starts
      from its configuration in cogmote, and a completed run writes it back
      (#307).
    - Without it the wizard's device and experiment panels open
      (:func:`~mxbiflow.cogsoma.rig.run_rig_wizard`, #318). Offline, the
      default, they use the experiment's own files and it is a local run, with
      no request to cogmoteGO but the sign-in check
      (:class:`~mxbiflow.local_run.LocalRun`); a completed local run writes
      each animal's configuration back to ``config/session.json``. Once the
      operator signs in on the device panel, they read and save cogmote's
      configuration and it is a run from cogmote.

    The experiment declares whether a run is recorded in CogMatrix (#290):
    with ``cogmatrix_session`` (a :class:`~mxbiflow.cogsoma.dto.cogmatrix.CogMatrixSession`)
    a run from cogmote creates a CogMatrix session and uploads the files the
    experiment names (``DataLogger(upload=True)``, ``MXBIFlow.upload_file``).
    Without it, the default, naming a file to upload raises, in either run.
    ``cogmatrix`` replaces the run's :class:`CogMatrixSync`, for tests.

    Every run goes through the same stages, whatever its source:
    :meth:`~mxbiflow.bootstrap.Run.configure`, the game loop is built,
    :meth:`~mxbiflow.bootstrap.Run.started`, the game loop plays, and
    :meth:`~mxbiflow.bootstrap.Run.ended`. SIGTERM, as from ``systemctl stop``,
    quits the game loop like the quit command. A run that refuses to start
    (:class:`~mxbiflow.errors.RunRefused`) is logged, reported by its source
    and exits with status 1; a crash is reported by its source and raised.

    ``--describe`` prints the experiment manifest (:mod:`mxbiflow.cogsoma.config.manifest`)
    and returns without a window, hardware or run.
    """
    flags = _parse_flags(argv)
    if flags is None:
        return
    if flags.describe:
        print(json.dumps(describe(scene_manager, get_base_path()), indent=2))
        return
    run: Run | None = None
    try:
        source = Source.COGMOTE if flags.from_cogmote else run_rig_wizard(scene_manager)
        if source is None:
            return
        run = (
            CogmoteRun(
                scene_manager,
                cogmatrix=cogmatrix or CogMatrixSync(),
                cogmatrix_session=cogmatrix_session,
            )
            if source is Source.COGMOTE
            else LocalRun(uploads_results=cogmatrix_session is not None)
        )
        config = run.configure()
        if config is None:
            return
        game = init_gameloop(scene_manager, config, max_fps)
        signal.signal(signal.SIGTERM, lambda *_: game.request_quit())
        mxbiflow = get_mxbiflow()
        run.started(mxbiflow)
        game.play()
        run.ended(mxbiflow)
    except RunRefused as error:
        logger.error("run not started: %s", error)
        if run is not None:
            run.refused(error)
        raise SystemExit(1) from error
    except (Exception, KeyboardInterrupt) as error:
        if run is not None:
            run.crashed(error)
        raise
