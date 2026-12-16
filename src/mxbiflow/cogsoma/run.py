"""A run from cogmote: the cogmote source of a run (#286, #301, #309).

The configuration has a ``cogmote`` section
(:class:`~mxbiflow.cogsoma.dto.cogmote.CogmoteSection`): it is the file
``--config`` names, so the run works as a systemd user service that cogmote
starts and stops, or cogmote's answer to the panels' last save. The run reads it
once and never asks cogmoteGO for it (#334). When it cannot start a run, the
refusal is sent as a critical notification and exits with status 1. Each subject
starts from the configuration cogmote sent; nothing is kept locally. A completed
run writes every subject's configuration back to cogmote as the first step after
it (:mod:`mxbiflow.cogsoma.config.subject_configs`, #307); an aborted or crashed
run writes nothing back.

Around the run it does the CogSoma work: it clears the last run's trials,
reports the run start, creates the CogMatrix session when the experiment
declares one (:class:`CogMatrixSync`, #290), completes earlier runs' uploads in
the background and records the camera (:class:`CameraRecording`). The session
is ended and given the files the experiment named and the session snapshot when
the game loop quits; what fails is completed in the background of a later run.
Without a ``cogmatrix_session`` the run creates no session and uploads nothing,
and the camera video is exported into the run's data directory instead and
stays on the rig. The run refuses to start, notified and with status 1, when
cogmoteGO does not take its running status (cogmote would neither show it nor
lock its configuration), and when MediaMTX cannot start recording, after
ending the session as aborted. A crashed
run still uploads what it named and the camera video, and ends its session as
aborted. SIGTERM, as from ``systemctl stop``, ends the game
loop like the quit command.

After the game loop, the run summary and the steps after it (CogMatrix, the
report) are reported to cogmote and shown on the rig screen without a confirm
step (:mod:`mxbiflow.cogsoma.report.run_end`). The report is sent when the session
config's ``send_email`` asks for it, however the run ended.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from dataclasses import dataclass
from datetime import timedelta
from threading import Thread
from typing import Any

from ..bootstrap import RunConfig
from ..core.configuration import Configuration
from ..core.context import MXBIFlow, get_mxbiflow
from ..core.path import get_base_path
from ..errors import RunRefused
from ..infra.post_processing import run_summary
from ..models.session import Session
from ..ui.run_end_screen import show_run_end
from ..utils.logger import logger
from .archive.camera_recording import (
    CameraRecording,
    CameraVideo,
    export_recording,
)
from .archive.cogmatrix_sync import CogMatrixSync
from .config.cogmote_config import (
    CogMatrixTarget,
    cogmatrix_target,
    cogmote_section,
    subject_ids,
)
from .config.manifest import experiment_name
from .config.subject_configs import SubjectWriteBack
from .dto.cogmatrix import CogMatrixSession
from .live.remote_control import RemoteControl
from .live.trial_status import TrialPublisher, clear_trials
from .report.crash_report import send_crash_report
from .report.notify import notify
from .report.run_end import (
    COGMATRIX_STEPS,
    CogmoteStatus,
    RunEnd,
    RunEndStep,
)
from .report.session_report import build_session_report, deliver_session_report


@dataclass(frozen=True)
class Recording:
    """A run the experiment wants in CogMatrix, and what it is recorded with."""

    declaration: CogMatrixSession
    target: CogMatrixTarget


class CogmoteRun:
    """A run from cogmote: configured by it, reported to cogmote and CogMatrix.

    ``configuration`` has a ``cogmote`` section. ``cogmatrix_session`` is the
    experiment's declaration that the run is recorded in CogMatrix; without it no
    session is created. A run started by hand with the operator signed in is the
    same run, after the panels saved the configuration
    (:mod:`mxbiflow.cogsoma.rig`, #318). Raises
    :class:`~mxbiflow.cogsoma.config.cogmote_config.CogmoteConfigError` when the
    section is invalid, a subject has no CogMatrix ID, or a run to record lacks
    what CogMatrix needs.
    """

    def __init__(
        self,
        configuration: Configuration,
        *,
        cogmatrix: CogMatrixSync,
        cogmatrix_session: CogMatrixSession | None,
    ) -> None:
        cogmote = cogmote_section(configuration)
        session = configuration.session
        self._write_back = SubjectWriteBack(
            configuration_id=cogmote.configuration_id,
            subject_ids=subject_ids(session),
        )
        self._recording = (
            None
            if cogmatrix_session is None
            else Recording(
                declaration=cogmatrix_session, target=cogmatrix_target(session, cogmote)
            )
        )
        self.config = RunConfig(
            session=session,
            hardware=configuration.hardware,
            device_name=cogmote.device_name,
            uploads_results=cogmatrix_session is not None,
            trial_publisher=TrialPublisher,
            remote_control=RemoteControl,
        )
        self._cogmatrix = cogmatrix
        self._session: Session | None = None
        self._camera: CameraRecording | None = None

    def started(self, mxbiflow: MXBIFlow) -> None:
        """Report the run start, create its CogMatrix session and start recording."""
        session = self._session = mxbiflow.session
        clear_trials()
        CogmoteStatus().run_started(session)
        try:
            self._camera = _start_recording(
                session,
                cogmatrix=self._cogmatrix,
                recording=self._recording,
            )
        except RunRefused as error:
            _abort_unstarted_run(self._cogmatrix, session, str(error))
            raise

    def ended(self, mxbiflow: MXBIFlow) -> None:
        """Stop recording, write the subjects back and record the run."""
        camera_video = _stop_camera(self._camera, mxbiflow)
        self._camera = None
        _end_run(mxbiflow, self._cogmatrix, camera_video, self._write_back)

    def refused(self, error: RunRefused) -> None:
        _report_not_started(str(error))

    def crashed(self, error: BaseException) -> None:
        send_crash_report(error, self._session)
        if self._session is not None:
            _end_crashed_run(self._cogmatrix, self._session, self._camera)


@contextmanager
def reported_to_cogmote() -> Iterator[None]:
    """Report what stops a run before its :class:`CogmoteRun` exists, and raise it again."""
    try:
        yield
    except RunRefused as error:
        _report_not_started(str(error))
        raise
    except (Exception, KeyboardInterrupt) as error:
        send_crash_report(error, None)
        raise


def _start_recording(
    session: Session,
    *,
    cogmatrix: CogMatrixSync,
    recording: Recording | None,
) -> CameraRecording | None:
    """Create the CogMatrix session; return the recording camera, None without one."""
    if recording is not None:
        cogmatrix.start(session, recording.declaration, target=recording.target)
    # Earlier runs' uploads, recordings among them, must not delay this one.
    Thread(target=cogmatrix.retry_pending, name="cogmatrix-retry", daemon=True).start()
    if not session.config.record_camera:
        return None
    camera = CameraRecording()
    camera.start()
    return camera


def _end_run(
    mxbiflow: MXBIFlow,
    cogmatrix: CogMatrixSync,
    camera_video: CameraVideo | None,
    write_back: SubjectWriteBack,
) -> None:
    session = mxbiflow.session
    send_report = session.send_email
    summary = run_summary(session, mxbiflow.trials)
    CogmoteStatus().publish_summary(summary)
    names: list[RunEndStep] = [RunEndStep.WRITE_BACK]
    if cogmatrix.has_session:
        names += [RunEndStep.END_SESSION, RunEndStep.UPLOAD_RESULTS] + (
            [RunEndStep.EXPORT_RECORDING, RunEndStep.UPLOAD_RECORDING]
            if camera_video
            else []
        )
    elif camera_video is not None:
        names.append(RunEndStep.EXPORT_RECORDING)
    if send_report:
        names.append(RunEndStep.SEND_REPORT)
    steps = RunEnd(names)

    def work() -> None:
        configs = _write_back(session, write_back, steps)
        if cogmatrix.has_session:
            try:
                cogmatrix.finish(
                    session,
                    camera_video=camera_video,
                    subject_configs=configs,
                    steps=steps,
                )
            except Exception as error:  # noqa: BLE001 - the report still goes out
                logger.exception("cannot record the run in CogMatrix")
                steps.fail(COGMATRIX_STEPS, str(error), retry=False)
        elif camera_video is not None:
            _export_locally(session, camera_video, steps)
        if send_report:
            steps.start(RunEndStep.SEND_REPORT)
            try:
                report = build_session_report(
                    session,
                    mxbiflow.trials,
                    experiment_name(get_base_path()),
                )
                steps.done(RunEndStep.SEND_REPORT, url=deliver_session_report(report))
            except Exception as error:  # noqa: BLE001 - logged by the report
                logger.exception("cannot send the session report")
                steps.fail(
                    [RunEndStep.SEND_REPORT],
                    str(error) or type(error).__name__,
                    retry=False,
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


def _write_back(
    session: Session, write_back: SubjectWriteBack, steps: RunEnd
) -> dict[str, Any] | None:
    """Write the subjects' configurations back to cogmote; return them, None when not written.

    A refusal or an unreachable cogmote fails the step: the next run then starts
    from the configurations this one started from.
    """
    steps.start(RunEndStep.WRITE_BACK)
    try:
        configs = write_back.configs(session)
        write_back.send(configs)
    except Exception as error:  # noqa: BLE001 - shown on the run end screen
        logger.exception("cannot write the subjects' configurations back to cogmote")
        steps.fail(
            [RunEndStep.WRITE_BACK], str(error) or type(error).__name__, retry=False
        )
        return None
    steps.done(RunEndStep.WRITE_BACK)
    return configs


def _export_locally(session: Session, camera_video: CameraVideo, steps: RunEnd) -> None:
    """Export the camera video of a run that is not in CogMatrix into its data directory.

    The MP4 files and their subtitles go to ``<data root>/<data path>/camera``, for
    fetching from the device; nothing is uploaded. A failed export leaves the
    segments to MediaMTX's retention.
    """
    directory = session.absolute_data_path
    if directory is None:
        steps.fail(
            [RunEndStep.EXPORT_RECORDING], "the session was never started", retry=False
        )
        return
    total = sum(s.stat().st_size for s in camera_video.segments if s.is_file())
    steps.start(RunEndStep.EXPORT_RECORDING, done=0, total=total, unit=True)
    written = 0

    def count_written(size: int) -> None:
        nonlocal written
        written += size
        steps.progress(RunEndStep.EXPORT_RECORDING, written)

    try:
        export_recording(camera_video, directory / "camera", on_bytes=count_written)
    except Exception as error:  # noqa: BLE001 - shown on the run end screen
        logger.exception("cannot export the camera recording")
        steps.fail(
            [RunEndStep.EXPORT_RECORDING],
            str(error) or type(error).__name__,
            retry=False,
        )
        return
    logger.info("camera recording exported to %s", directory / "camera")
    steps.done(RunEndStep.EXPORT_RECORDING)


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


def _abort_unstarted_run(
    cogmatrix: CogMatrixSync, session: Session, reason: str
) -> None:
    """End a run that does not start as aborted.

    The device already shows it running, so the run end reports it failed.
    """
    steps = RunEnd([RunEndStep.RUN])
    steps.fail([RunEndStep.RUN], reason, retry=False)
    try:
        session.end()
        cogmatrix.finish(session, aborted=True)
    finally:
        steps.close()


def _end_crashed_run(
    cogmatrix: CogMatrixSync, session: Session, camera: CameraRecording | None
) -> None:
    if cogmatrix.has_session:
        steps = RunEnd([RunEndStep.RUN, *COGMATRIX_STEPS])
    else:
        steps = RunEnd(
            [RunEndStep.RUN, RunEndStep.EXPORT_RECORDING]
            if camera is not None
            else [RunEndStep.RUN]
        )
    steps.fail([RunEndStep.RUN], "the run crashed; see the crash report", retry=False)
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
