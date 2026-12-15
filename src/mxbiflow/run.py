"""Run an experiment: every run goes through the same stages (#286, #301, #309).

A run gets its configuration once, in one of three ways (#334): from the file
``--config`` names, from the panels saved to cogmote, or from the panels saved to
the experiment's own files. The first two are a
:class:`~mxbiflow.cogsoma.run.CogmoteRun`, the third a
:class:`~mxbiflow.local_run.LocalRun`, each a :class:`~mxbiflow.bootstrap.Run`.
:func:`run_experiment` then builds the game loop
(:func:`~mxbiflow.bootstrap.init_gameloop`), starts, plays and ends the run,
and hands a refusal or a crash to it.
"""

import signal
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from cyclopts import App, Parameter

from .bootstrap import Run, init_gameloop
from .cogsoma.archive.cogmatrix_sync import CogMatrixSync
from .cogsoma.config.cogmote_config import read_device_config
from .cogsoma.config.manifest import experiment_manifest
from .cogsoma.dto.cogmatrix import CogMatrixSession
from .cogsoma.rig import SavedLocally, SavedToCogmote, run_rig_wizard
from .cogsoma.run import CogmoteRun, reported_to_cogmote
from .core.context import get_mxbiflow
from .core.path import get_base_path
from .errors import RunRefused
from .local_run import LocalRun, local_run_config
from .scene import SceneManager
from .utils.logger import logger


@Parameter(name="*")
@dataclass(frozen=True, kw_only=True)
class RunFlags:
    """The command-line flags of a run."""

    config: Path | None = None
    """Run from cogmote: take the whole configuration from this file, without the panels."""

    manifest: bool = False
    """Print the experiment manifest as JSON and exit, without a run."""

    def argv(self) -> list[str]:
        config = [] if self.config is None else ["--config", str(self.config)]
        return config + (["--manifest"] if self.manifest else [])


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
    cogmatrix_session: CogMatrixSession | None = None,
) -> None:
    """Configure, play and report one run; one process run is one session.

    A run takes its configuration once, before it exists (#286, #334):

    - With ``--config <path>`` (in ``argv``, default ``sys.argv[1:]``) the
      experiment and the hardware come only from that file, the device
      configuration cogmote composed, and the run is reported to cogmote and
      recorded in CogMatrix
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
      configuration and it is a run from cogmote, with the configuration of the
      last save.

    The experiment declares whether a run is recorded in CogMatrix (#290):
    with ``cogmatrix_session`` (a :class:`~mxbiflow.cogsoma.dto.cogmatrix.CogMatrixSession`)
    a run from cogmote creates a CogMatrix session and uploads the files the
    experiment names (``DataLogger(upload=True)``, ``MXBIFlow.upload_file``).
    Without it, the default, naming a file to upload raises, in either run.

    Every run goes through the same stages, whatever its source: the game loop
    is built from its configuration,
    :meth:`~mxbiflow.bootstrap.Run.started`, the game loop plays, and
    :meth:`~mxbiflow.bootstrap.Run.ended`. SIGTERM, as from ``systemctl stop``,
    quits the game loop like the quit command. A run that refuses to start
    (:class:`~mxbiflow.errors.RunRefused`) is logged, reported by its source
    and exits with status 1; a crash is reported by its source and raised.

    ``--manifest`` prints the experiment manifest (:mod:`mxbiflow.cogsoma.config.manifest`)
    and returns without a window, hardware or run.
    """
    flags = _parse_flags(argv)
    if flags is None:
        return
    if flags.manifest:
        manifest = experiment_manifest(scene_manager, get_base_path())
        print(manifest.model_dump_json(by_alias=True, indent=2))
        return
    run: Run | None = None
    try:
        run = _build_run(scene_manager, flags.config, cogmatrix_session)
        if run is None:
            return
        game = init_gameloop(scene_manager, run.config, max_fps)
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


def _build_run(
    scene_manager: SceneManager,
    config_file: Path | None,
    cogmatrix_session: CogMatrixSession | None,
) -> Run | None:
    """Get the run's configuration and build the run; ``None`` when the panels are closed."""
    if config_file is not None:
        with reported_to_cogmote():
            device_config = read_device_config(config_file)
    else:
        match run_rig_wizard(scene_manager):
            case None:
                return None
            case SavedLocally():
                return LocalRun(
                    config=local_run_config(
                        uploads_results=cogmatrix_session is not None
                    )
                )
            case SavedToCogmote(device_config):
                pass
    with reported_to_cogmote():
        return CogmoteRun(
            scene_manager,
            device_config=device_config,
            cogmatrix=CogMatrixSync(),
            cogmatrix_session=cogmatrix_session,
        )
