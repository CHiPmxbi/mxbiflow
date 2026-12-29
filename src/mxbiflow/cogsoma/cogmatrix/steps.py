"""The steps that give CogMatrix a session, with their progress.

The end of a run (``.service``) and ``.upload_command`` do the same steps.
``cogmatrix.pending_session.PendingSession`` does the requests and skips what is
done; this module adds the camera recording and the progress.
"""

from cogmatrix.pending_session import PendingSession

from ...infra.progress import Progress, Step
from ..camera.export import ExportError
from ..camera.service import export_with_progress
from .session_data import SessionData

END_SESSION = Step("end_session", "End the CogMatrix session")
UPLOAD_RESULTS = Step("upload_results", "Upload the results")
UPLOAD_VIDEO = Step("upload_recording", "Upload the camera recording")


def complete(
    cogmatrix_session: PendingSession, session_data: SessionData, progress: Progress
) -> None:
    """Give CogMatrix everything it lacks of a session that was played to its end.

    The results come before the recording, which takes longer. Raises what stopped it,
    with the record saved up to there.
    """
    cogmatrix_session.create_session()
    end_session(cogmatrix_session, progress)
    upload_results(cogmatrix_session, progress)
    upload_video(cogmatrix_session, session_data, progress)
    cogmatrix_session.close()
    cogmatrix_session.forget()


def complete_aborted(cogmatrix_session: PendingSession, progress: Progress) -> None:
    """End the session and upload nothing.

    Its list of files stays open: closing it would start the analysis.
    """
    cogmatrix_session.create_session()
    end_session(cogmatrix_session, progress)
    cogmatrix_session.forget()


def export_camera_video(
    cogmatrix_session: PendingSession, session_data: SessionData, progress: Progress
) -> None:
    """Export the camera video to standard MP4 next to the record.

    Raises with the segments untouched; another export starts over.
    """
    if session_data.camera_video is None or session_data.exported:
        return
    export_with_progress(
        session_data.camera_video, cogmatrix_session.directory / "camera", progress
    )
    session_data.exported = True
    session_data.save(cogmatrix_session.directory)


def end_session(cogmatrix_session: PendingSession, progress: Progress) -> None:
    progress.start(END_SESSION)
    ended_at = cogmatrix_session.record.ended_at
    if ended_at is None:
        raise RuntimeError("session has no saved end time")
    cogmatrix_session.end_session(ended_at)
    progress.done(END_SESSION, url=cogmatrix_session.url)


def upload_results(cogmatrix_session: PendingSession, progress: Progress) -> None:
    """Upload the files the experiment listed."""
    files = cogmatrix_session.record.files
    progress.start(UPLOAD_RESULTS, total=len(files))
    cogmatrix_session.upload(files)
    progress.advance(UPLOAD_RESULTS, len(files))
    progress.done(UPLOAD_RESULTS)


def upload_video(
    cogmatrix_session: PendingSession, session_data: SessionData, progress: Progress
) -> None:
    """Upload the exported camera video, if there is one, and delete the segments it
    was exported from."""
    if session_data.camera_video is None:
        return
    if not session_data.exported:
        raise ExportError("the camera recording is not exported")
    exports = sorted((cogmatrix_session.directory / "camera").glob("*"))
    progress.start(
        UPLOAD_VIDEO, total=sum(f.stat().st_size for f in exports), in_bytes=True
    )
    cogmatrix_session.upload(
        {f"camera-{f.name}": f for f in exports},
        on_progress=lambda sent: progress.advance(UPLOAD_VIDEO, sent),
    )
    for segment in session_data.camera_video.segments:
        segment.unlink(missing_ok=True)
    progress.done(UPLOAD_VIDEO)
