"""A run from cogmote: the cogmote launch adapter (#286, #301).

The experiment and the hardware come only from cogmoteGO, without the wizard or
a local configuration file, so the run works as a systemd user service that
cogmote starts and stops. When cogmoteGO is unreachable, has no experiment,
hardware preset or device name, or sends one that cannot start, such as an
unknown stage, the run is sent as a critical notification and exits with
status 1. Each subject starts from the progress and settings cogmote sent;
nothing is kept locally (#285). Progress a completed run could not record in
CogMatrix blocks the next start: it is written, and the start refused and
notified either way (:meth:`CogMatrixSync.record_pending_progress`).

Around the run it does the CogSoma work: it clears the last run's trials,
reports the run start, creates the CogMatrix session when the experiment
declares one (:class:`CogMatrixSync`, #290), completes earlier runs' uploads in
the background and records the camera (:class:`CameraRecording`). The session
is ended and given the files the experiment named and the session snapshot when
the game loop quits; what fails is completed in the background of a later run.
Without a ``cogmatrix_session`` the run creates no session and uploads nothing,
and the camera video is exported into the run's data directory instead and
stays on the rig. The run refuses to start, notified and with status 1, when
MediaMTX cannot start recording, after ending the session as aborted. A crashed
run still uploads what it named and the camera video, and ends its session as
aborted without progress. SIGTERM, as from ``systemctl stop``, ends the game
loop like the quit command.

After the game loop, the run summary and the steps after it (CogMatrix, the
report) are reported to cogmote and shown on the rig screen without a confirm
step (:mod:`mxbiflow.cogsoma.report.run_end`). The report is sent when the session
config's ``send_email`` asks for it, however the run ended.
"""

import signal
from collections.abc import Sequence
from datetime import timedelta
from threading import Thread

from pymotego import Client

from ..bootstrap import RunConfig, init_gameloop
from ..core.context import MXBIFlow, get_mxbiflow
from ..core.path import get_base_path
from ..infra.hardware_config import HardwareConfigError
from ..infra.post_processing import run_summary
from ..models.progress import Progress
from ..models.session import Session
from ..scene import SceneManager
from ..ui.run_end_screen import show_run_end
from ..utils.logger import logger
from .archive.camera_recording import (
    CameraRecording,
    CameraStartError,
    CameraVideo,
    export_recording,
)
from .archive.cogmatrix_sync import CogMatrixSync
from .config.cogmote_config import (
    CogmoteConfigError,
    experiment_config,
    read_cogmote_config,
    session_config_from_experiment,
)
from .config.hardware_config import cogmote_device_name, cogmote_hardware_config
from .config.manifest import experiment_name
from .dto.cogmatrix import CogMatrixSession
from .live.remote_control import RemoteControl
from .live.trial_status import TrialPublisher, clear_trials
from .report.crash_report import send_crash_report
from .report.notify import notify
from .report.run_end import (
    COGMATRIX_STEPS,
    END_SESSION,
    EXPORT_RECORDING,
    SEND_REPORT,
    UPLOAD_RECORDING,
    UPLOAD_RESULTS,
    CogmoteStatus,
    RunEnd,
)
from .report.session_report import build_session_report, deliver_session_report


def cogmote_run_config(
    stages: Sequence[str],
    client: Client | None = None,
    *,
    progress_model: type[Progress] = Progress,
    uploads_results: bool = False,
) -> RunConfig:
    """Return the configuration of a run from cogmote, read from cogmoteGO.

    The run publishes its trials and takes remote commands through cogmoteGO.
    Raises :class:`~mxbiflow.cogsoma.config.cogmote_config.CogmoteConfigError` or
    :class:`~mxbiflow.infra.hardware_config.HardwareConfigError` when cogmoteGO
    is unreachable, has no experiment, hardware preset or device name, or sends
    one that cannot start a run.
    """
    config = read_cogmote_config(client)
    hardware = cogmote_hardware_config(config)
    device_name = cogmote_device_name(config)
    session = session_config_from_experiment(
        experiment_config(config), stages=stages, progress_model=progress_model
    )
    return RunConfig(
        session=session,
        hardware=hardware,
        device_name=device_name,
        progress_model=progress_model,
        uploads_results=uploads_results,
        trial_publisher=TrialPublisher,
        remote_control=RemoteControl,
    )


def run_from_cogmote(
    scene_manager: SceneManager,
    *,
    max_fps: int,
    cogmatrix: CogMatrixSync,
    progress_model: type[Progress],
    cogmatrix_session: CogMatrixSession | None,
) -> None:
    """Configure the run from cogmoteGO, play it and do the CogSoma work around it."""
    session: Session | None = None
    camera: CameraRecording | None = None
    try:
        cogmatrix.record_pending_progress()
        config = cogmote_run_config(
            list(scene_manager.scenes),
            progress_model=progress_model,
            uploads_results=cogmatrix_session is not None,
        )
        game = init_gameloop(scene_manager, config, max_fps)
        signal.signal(signal.SIGTERM, lambda *_: game.request_quit())
        mxbiflow = get_mxbiflow()
        session = mxbiflow.session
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
        _end_run(mxbiflow, cogmatrix, camera_video)
    except (CogmoteConfigError, HardwareConfigError, CameraStartError) as error:
        logger.error("run not started: %s", error)
        _report_not_started(str(error))
        raise SystemExit(1) from error
    except Exception as exc:
        send_crash_report(exc, session)
        if session is not None:
            _end_crashed_run(cogmatrix, session, camera)
        raise


def _end_run(
    mxbiflow: MXBIFlow,
    cogmatrix: CogMatrixSync,
    camera_video: CameraVideo | None,
) -> None:
    session = mxbiflow.session
    send_report = session.send_email
    summary = run_summary(session, mxbiflow.trials)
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
    steps = RunEnd(names)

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
        work,
        steps=lambda: steps.steps,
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
