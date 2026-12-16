"""Run an experiment: every run goes through the same stages (#286, #301, #309).

A run gets its :class:`~mxbiflow.core.configuration.Configuration` once (#334,
#343): from the file ``--config`` names, from the panels saved to cogmote, or
from the panels saved to the experiment's own file. With a ``cogmote`` section it
is a :class:`~mxbiflow.cogsoma.run.CogmoteRun`, without one a
:class:`~mxbiflow.local_run.LocalRun`, each a :class:`~mxbiflow.bootstrap.Run`.
:func:`run_experiment` then checks the configuration
(:mod:`mxbiflow.validation`), builds the game loop
(:func:`~mxbiflow.bootstrap.init_gameloop`), starts, plays and ends the run,
hands a refusal or a crash to it, and reports the start to systemd
(:mod:`mxbiflow.utils.systemd`).
"""

import signal
from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from cyclopts import App, Parameter

from .bootstrap import Run, init_gameloop
from .cogsoma.archive.cogmatrix_sync import CogMatrixSync
from .cogsoma.config.manifest import experiment_manifest
from .cogsoma.dto.cogmatrix import CogMatrixSession
from .cogsoma.rig import SavedLocally, SavedToCogmote, run_rig_wizard
from .cogsoma.run import CogmoteRun, reported_to_cogmote
from .core.configuration import Configuration
from .core.context import get_mxbiflow
from .core.path import get_base_path, get_run_config_path
from .errors import RunRefused
from .local_run import LocalRun
from .scene import SceneManager
from .utils.logger import logger
from .utils.systemd import notify_failed, notify_ready
from .validation import check_hardware, check_session_config


@Parameter(name="*")
@dataclass(frozen=True, kw_only=True)
class RunFlags:
    """The command-line flags of a run."""

    config: Path | None = None
    """Take the whole configuration from this file, without the panels."""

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

    - With ``--config <path>`` (in ``argv``, default ``sys.argv[1:]``) it comes
      only from that file. One with a ``cogmote`` section, as cogmote sends it, is
      a run from cogmote: it is reported to cogmote and recorded in CogMatrix
      (:class:`~mxbiflow.cogsoma.run.CogmoteRun`), and a completed run writes
      each subject's configuration back to cogmote (#307). One without is a local
      run that writes them back to the file.
    - Without it the wizard's device and experiment panels open
      (:func:`~mxbiflow.cogsoma.rig.run_rig_wizard`, #318). Offline, the
      default, they use the experiment's own file and it is a local run, with
      no request to cogmoteGO but the sign-in check
      (:class:`~mxbiflow.local_run.LocalRun`); a completed local run writes
      each subject's configuration back to ``config/run.json``. Once the
      operator signs in on the device panel, they read and save cogmote's
      configuration and it is a run from cogmote, with the configuration of the
      last save.

    The experiment declares whether a run is recorded in CogMatrix (#290):
    with ``cogmatrix_session`` (a :class:`~mxbiflow.cogsoma.dto.cogmatrix.CogMatrixSession`)
    a run from cogmote creates a CogMatrix session and uploads the files the
    experiment names (``DataLogger(upload=True)``, ``MXBIFlow.upload_file``).
    Without it, the default, naming a file to upload raises, in either run.

    Every run goes through the same stages, whatever its source: its configuration
    is checked against the experiment
    (:func:`~mxbiflow.validation.check_session_config`), the game loop is built,
    :meth:`~mxbiflow.bootstrap.Run.started`, the game loop plays, and
    :meth:`~mxbiflow.bootstrap.Run.ended`. SIGTERM, as from ``systemctl stop``,
    quits the game loop like the quit command, and ends a run that has not started
    playing. A run that refuses to start
    (:class:`~mxbiflow.errors.RunRefused`) is logged, reported by its source
    and exits with status 1; a crash is reported by its source and raised. A
    systemd unit with ``Type=notify`` is ready once the game loop is about to play,
    and gets the reason when that does not happen.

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
    ready = False
    try:
        run = _build_run(scene_manager, flags.config, cogmatrix_session)
        if run is None:
            return
        check_hardware(run.config.hardware)
        check_session_config(run.config.session, scene_manager)
        game = init_gameloop(scene_manager, run.config, max_fps)
        mxbiflow = get_mxbiflow()
        run.started(mxbiflow)
        # Until here SIGTERM ends the process, so a start that hangs can be stopped.
        signal.signal(signal.SIGTERM, lambda *_: game.request_quit())
        notify_ready()
        ready = True
        game.play()
        run.ended(mxbiflow)
    except RunRefused as error:
        logger.error("run not started: %s", error)
        # First: what the source still does may outlast systemd's patience.
        notify_failed(str(error))
        if run is not None:
            run.refused(error)
        raise SystemExit(1) from error
    except (Exception, KeyboardInterrupt) as error:
        if not ready:
            notify_failed(f"{type(error).__name__}: {error}")
        if run is not None:
            run.crashed(error)
        raise


def _build_run(
    scene_manager: SceneManager,
    config_file: Path | None,
    cogmatrix_session: CogMatrixSession | None,
) -> Run | None:
    """Get the run's configuration and build the run; ``None`` when the panels are closed."""
    uploads_results = cogmatrix_session is not None
    path = config_file or get_run_config_path()
    if config_file is not None:
        with reported_to_cogmote():
            configuration = Configuration.read(config_file)
    else:
        match run_rig_wizard(scene_manager):
            case None:
                return None
            case SavedLocally():
                configuration = Configuration.read(path)
            case SavedToCogmote(configuration):
                pass
    if configuration.cogmote is None:
        return LocalRun(configuration, path=path, uploads_results=uploads_results)
    with reported_to_cogmote():
        return CogmoteRun(
            configuration,
            cogmatrix=CogMatrixSync(),
            cogmatrix_session=cogmatrix_session,
        )
