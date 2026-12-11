"""Run an experiment: from cogmote, or locally through the wizard."""

import json
import signal
from collections.abc import Sequence
from dataclasses import dataclass
from datetime import timedelta
from threading import Thread

from cyclopts import App, Parameter

from .bootstrap import RunConfig, cogmote_run_config, init_gameloop, local_run_config
from .cogsoma.camera_recording import (
    CameraRecording,
    CameraStartError,
    CameraVideo,
    export_recording,
)
from .cogsoma.cogmatrix_sync import CogMatrixSync
from .cogsoma.cogmote_config import CogmoteConfigError
from .cogsoma.crash_report import send_crash_report
from .cogsoma.dto import CogMatrixSession
from .cogsoma.manifest import describe, experiment_name
from .cogsoma.notify import notify
from .cogsoma.run_end import (
    COGMATRIX_STEPS,
    END_SESSION,
    EXPORT_RECORDING,
    SEND_REPORT,
    UPLOAD_RECORDING,
    UPLOAD_RESULTS,
    CogmoteStatus,
    RunEnd,
    run_summary,
)
from .cogsoma.trial_status import clear_trials
from .core.config_store import InvalidConfigError
from .core.context import MXBIFlow, get_mxbiflow
from .core.path import get_base_path
from .infra.post_processing import build_session_report, deliver_session_report
from .models.progress import Progress
from .models.session import Session
from .scene import SceneManager
from .ui import run_wizard
from .ui.run_end_screen import show_run_end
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
    progress_model: type[Progress] = Progress,
    cogmatrix_session: CogMatrixSession | None = None,
) -> None:
    """Configure, play and report one run; one process run is one session.

    A run has one source of configuration, picked here once (#286):

    - With ``--from-cogmote`` (in ``argv``, default ``sys.argv[1:]``) the
      experiment and the hardware come only from cogmoteGO, without the wizard
      or a local configuration file, so the run works as a systemd user service
      that cogmote starts and stops. When cogmoteGO is unreachable, has no
      experiment, hardware preset or device name, or sends one that cannot
      start, such as an unknown stage, the run is sent as a critical
      notification and exits with status 1. Each subject starts from the
      progress and settings cogmote sent, validated with ``progress_model``
      (a subclass of :class:`~mxbiflow.models.Progress` for an
      experiment with its own progress fields); nothing is kept locally (#285).
      Progress a completed run could not record in CogMatrix blocks the next
      start: it is written, and the start refused and notified either way
      (:meth:`CogMatrixSync.record_pending_progress`).
      An invalid file in a local run is logged and exits with status 1.
    - Without it the run is local: the wizard and the experiment's own files
      (``db.json``, ``config/mxbi.json``) only. It makes no request to
      cogmoteGO: no status, trials, summary, command proxy, CogMatrix, camera,
      report or notification. Trial data goes to the data directory as usual,
      the rig screen shows the summary, and a crash is logged and raised.

    The rest describes a run from cogmote.

    The experiment declares whether a run is recorded in CogMatrix (#290):
    with ``cogmatrix_session`` (a :class:`~mxbiflow.cogsoma.dto.CogMatrixSession`) the
    session is created once the game loop is set up (:class:`CogMatrixSync`),
    ended and given the files the experiment named (``DataLogger(upload=True)``,
    ``MXBIFlow.upload_file``) and the session snapshot when the game loop quits;
    what fails is completed in the background of a later run. Without it, the
    default, the run creates no session and uploads nothing, as for calibration
    or hardware tests, and naming a file to upload raises. With ``record_camera``
    in the configuration the rig camera is recorded during the game loop and
    uploaded with the files (:class:`CameraRecording`); without ``cogmatrix_session`` it
    is exported into the run's data directory instead and stays on the rig. The
    run refuses to start, notified and with status 1, when MediaMTX cannot start
    recording, after ending the session as aborted. A crashed run still uploads what it named and the
    camera video, and ends its session as aborted without progress. SIGTERM, as
    from ``systemctl stop``, ends the game loop like the quit command.

    After the game loop, the run summary and the steps after it (CogMatrix,
    the report) are reported to cogmote and shown on the rig screen without a
    confirm step (:mod:`mxbiflow.cogsoma.run_end`). The report is sent when the
    session config's ``send_email`` asks for it, however the run ended.

    ``--describe`` prints the experiment manifest (:mod:`mxbiflow.cogsoma.manifest`)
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

    from_cogmote = flags.from_cogmote
    session: Session | None = None
    camera: CameraRecording | None = None
    cogmatrix = cogmatrix or CogMatrixSync()
    try:
        config: RunConfig
        if from_cogmote:
            cogmatrix.record_pending_progress()
            config = cogmote_run_config(
                list(scene_manager.scenes), progress_model=progress_model
            )
        else:
            if not run_wizard(scene_manager):
                return
            config = local_run_config()
        game = init_gameloop(scene_manager, config, max_fps)
        signal.signal(signal.SIGTERM, lambda *_: game.request_quit())
        mxbiflow = get_mxbiflow()
        session = mxbiflow.session
        session.set_uploads_results(cogmatrix_session is not None)
        if from_cogmote:
            clear_trials()
            CogmoteStatus().run_started(session)
            if cogmatrix_session is not None:
                cogmatrix.start(session, cogmatrix_session)
            # Earlier runs' uploads, recordings among them, must not delay this one.
            Thread(
                target=cogmatrix.retry_pending, name="cogmatrix-retry", daemon=True
            ).start()
            if session.config.record_camera:
                camera = CameraRecording()
                try:
                    camera.start()
                except CameraStartError:
                    camera = None
                    _abort_unstarted_run(cogmatrix, session)
                    raise
        game.play()
        camera_video = _stop_camera(camera, mxbiflow)
        camera = None
        _end_run(mxbiflow, cogmatrix, camera_video, from_cogmote=from_cogmote)
    except (CogmoteConfigError, InvalidConfigError, CameraStartError) as error:
        logger.error("run not started: %s", error)
        if from_cogmote:
            _report_not_started(str(error))
        raise SystemExit(1) from error
    except Exception as exc:
        if not from_cogmote:
            logger.exception("the run crashed")
            raise
        send_crash_report(exc, session)
        if session is not None:
            _end_crashed_run(cogmatrix, session, camera)
        raise


def _end_run(
    mxbiflow: MXBIFlow,
    cogmatrix: CogMatrixSync,
    camera_video: CameraVideo | None,
    *,
    from_cogmote: bool,
) -> None:
    session = mxbiflow.session
    send_report = session.send_email and from_cogmote
    summary = run_summary(session, mxbiflow.trials)
    if from_cogmote:
        CogmoteStatus().publish_summary(summary)
    names: list[str] = []
    if cogmatrix.has_session:
        names += [END_SESSION, UPLOAD_RESULTS] + (
            [EXPORT_RECORDING, UPLOAD_RECORDING] if camera_video else []
        )
    elif camera_video is not None:
        names.append(EXPORT_RECORDING)
    if send_report:
        names.append(SEND_REPORT)
    steps = RunEnd(names, from_cogmote=from_cogmote)

    def work() -> None:
        if cogmatrix.has_session:
            try:
                cogmatrix.finish(session, camera_video=camera_video, steps=steps)
            except Exception as error:  # noqa: BLE001 - the report still goes out
                logger.exception("cannot record the run in CogMatrix")
                steps.fail(COGMATRIX_STEPS, str(error), retry=False)
        elif camera_video is not None:
            _export_locally(session, camera_video, steps)
        if send_report:
            steps.start(SEND_REPORT)
            try:
                report = build_session_report(
                    session,
                    mxbiflow.trials,
                    experiment_name(get_base_path()),
                )
                steps.done(SEND_REPORT, url=deliver_session_report(report))
            except Exception as error:  # noqa: BLE001 - logged by the report
                logger.exception("cannot send the session report")
                steps.fail(
                    [SEND_REPORT], str(error) or type(error).__name__, retry=False
                )

    screen = mxbiflow.mxbi.screen_size
    show_run_end(
        summary,
        steps,
        work,
        size=(screen.width, screen.height),
        fullscreen=session.fullscreen,
    )
    steps.close()


def _export_locally(session: Session, camera_video: CameraVideo, steps: RunEnd) -> None:
    """Export the camera video of a run that is not in CogMatrix into its data directory.

    The MP4 files and their subtitles go to ``<data root>/<data path>/camera``, for
    fetching from the device; nothing is uploaded. A failed export leaves the
    segments to MediaMTX's retention.
    """
    directory = session.absolute_data_path
    if directory is None:
        steps.fail([EXPORT_RECORDING], "the session was never started", retry=False)
        return
    total = sum(s.stat().st_size for s in camera_video.segments if s.is_file())
    steps.start(EXPORT_RECORDING, done=0, total=total, unit=True)
    written = 0

    def count_written(size: int) -> None:
        nonlocal written
        written += size
        steps.progress(EXPORT_RECORDING, written)

    try:
        export_recording(camera_video, directory / "camera", on_bytes=count_written)
    except Exception as error:  # noqa: BLE001 - shown on the run end screen
        logger.exception("cannot export the camera recording")
        steps.fail([EXPORT_RECORDING], str(error) or type(error).__name__, retry=False)
        return
    logger.info("camera recording exported to %s", directory / "camera")
    steps.done(EXPORT_RECORDING)


def _report_not_started(reason: str) -> None:
    try:
        notify("mxbiflow run not started", reason, severity="critical")
    except Exception:  # noqa: BLE001 - the log keeps the reason when cogmoteGO is absent
        logger.exception("cannot send the not-started notification")


def _stop_camera(
    camera: CameraRecording | None, mxbiflow: MXBIFlow
) -> CameraVideo | None:
    if camera is None:
        return None
    latency = timedelta(milliseconds=mxbiflow.session.config.capture_latency_ms)
    return camera.stop(mxbiflow.trials, capture_latency=latency)


def _abort_unstarted_run(cogmatrix: CogMatrixSync, session: Session) -> None:
    """End a run that does not start as aborted, without progress."""
    session.end()
    cogmatrix.finish(session, aborted=True)


def _end_crashed_run(
    cogmatrix: CogMatrixSync, session: Session, camera: CameraRecording | None
) -> None:
    if cogmatrix.has_session:
        steps = RunEnd(["run", *COGMATRIX_STEPS])
    else:
        steps = RunEnd(["run", EXPORT_RECORDING] if camera is not None else ["run"])
    steps.fail(["run"], "the run crashed; see the crash report", retry=False)
    try:
        if session.start_at is not None and session.end_at is None:
            session.end()
        camera_video = _stop_camera(camera, get_mxbiflow())
        if cogmatrix.has_session:
            cogmatrix.finish(
                session, aborted=True, camera_video=camera_video, steps=steps
            )
        elif camera_video is not None:
            _export_locally(session, camera_video, steps)
    except Exception:  # noqa: BLE001 - the crash report is already out
        logger.exception("cannot record the aborted run in CogMatrix")
    finally:
        steps.close()
