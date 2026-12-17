"""The steps that give CogMatrix a session, with their progress.

The end of a run (:mod:`.service`) and the command for what failed there
(:mod:`.upload_command`) do the same steps. The requests are those of
:class:`cogmatrix.recorded_session.RecordedSession`, which skips what is done; what is
here is mxbiflow's: the camera recording and the progress.
"""

from cogmatrix.recorded_session import RecordedSession

from ...infra.progress import Progress, Step
from ..camera.export import ExportError
from ..camera.service import export_with_progress
from .local_data import LocalData

END_SESSION = Step("end_session", "End the CogMatrix session")
UPLOAD_RESULTS = Step("upload_results", "Upload the results")
UPLOAD_RECORDING = Step("upload_recording", "Upload the camera recording")


def complete(recorded: RecordedSession, local: LocalData, progress: Progress) -> None:
    """Give CogMatrix everything it lacks of a session that was played to its end.

    The results come before the recording, which takes longer. Raises what stopped it,
    with the record saved up to there.
    """
    recorded.create_session()
    end_session(recorded, progress)
    upload_results(recorded, progress)
    upload_recording(recorded, local, progress)
    recorded.close()
    recorded.forget()


def complete_aborted(recorded: RecordedSession, progress: Progress) -> None:
    """End the session and upload nothing.

    Its list of files stays open: closing it would start the analysis.
    """
    recorded.create_session()
    end_session(recorded, progress)
    recorded.forget()


def export_camera_video(
    recorded: RecordedSession, local: LocalData, progress: Progress
) -> None:
    """Export the camera video to standard MP4 next to the record (#245).

    Raises with the segments untouched; another export starts over.
    """
    if local.camera_video is None or local.exported:
        return
    export_with_progress(local.camera_video, recorded.directory / "camera", progress)
    local.exported = True
    local.save(recorded.directory)


def end_session(recorded: RecordedSession, progress: Progress) -> None:
    progress.start(END_SESSION)
    recorded.end_session()
    progress.done(END_SESSION, url=recorded.url)


def upload_results(recorded: RecordedSession, progress: Progress) -> None:
    """Upload the files the experiment listed."""
    files = recorded.record.files
    progress.start(UPLOAD_RESULTS, total=len(files))
    recorded.upload(files)
    progress.advance(UPLOAD_RESULTS, len(files))
    progress.done(UPLOAD_RESULTS)


def upload_recording(
    recorded: RecordedSession, local: LocalData, progress: Progress
) -> None:
    """Upload the exported camera video, if there is one, and delete the segments it
    was exported from."""
    if local.camera_video is None:
        return
    if not local.exported:
        raise ExportError("the camera recording is not exported")
    exports = sorted((recorded.directory / "camera").glob("*"))
    progress.start(
        UPLOAD_RECORDING, total=sum(f.stat().st_size for f in exports), in_bytes=True
    )
    recorded.upload(
        {f"camera-{f.name}": f for f in exports},
        on_progress=lambda sent: progress.advance(UPLOAD_RECORDING, sent),
    )
    for segment in local.camera_video.segments:
        segment.unlink(missing_ok=True)
    progress.done(UPLOAD_RECORDING)
