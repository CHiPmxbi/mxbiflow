"""The steps that give CogMatrix a session, with their progress.

The end of a run (``.service``) and ``.upload_command`` do the same steps.
``cogmatrix.pending_session.PendingSession`` does the requests and skips what is
done; this module adds the camera recording and the progress.
"""

from pathlib import Path

from cogmatrix.pending_session import PendingSession

from ...infra.progress import Progress, Step
from ..camera.export import ExportError
from ..camera.service import export_with_progress
from .session_data import SessionData

END_SESSION = Step("end_session", "End the CogMatrix session")
UPLOAD_RESULTS = Step("upload_results", "Upload the results")
UPLOAD_VIDEO = Step("upload_recording", "Upload the camera recording")


def queue_files(pending: PendingSession, files: dict[str, Path]) -> None:
    for name, path in files.items():
        if name in pending.record.files and pending.record.files[name] != path:
            raise ValueError(f"another file is pending for {name}")
    pending.record.files.update(files)
    pending.save()


def complete(
    cogmatrix_session: PendingSession, session_data: SessionData, progress: Progress
) -> None:
    """Attempt remaining files even when the previous end request failed."""
    if _results(cogmatrix_session):
        with progress.step(UPLOAD_RESULTS):
            upload_results(cogmatrix_session, progress)
    if session_data.camera_video is not None:
        with progress.step(UPLOAD_VIDEO):
            upload_video(cogmatrix_session, session_data, progress)
    errors = [
        s.reason
        for s in progress.steps
        if s.state == "failed" and s.step in (END_SESSION, UPLOAD_RESULTS, UPLOAD_VIDEO)
    ]
    if errors:
        raise RuntimeError("; ".join(str(reason) for reason in errors))
    cogmatrix_session.record.error = None
    cogmatrix_session.save()


def complete_aborted(cogmatrix_session: PendingSession, progress: Progress) -> None:
    if not cogmatrix_session.record.created:
        cogmatrix_session.create_session()
    end_session(cogmatrix_session, progress)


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
    ended_at = cogmatrix_session.record.ended_at
    if ended_at is None:
        raise RuntimeError("session has no saved end time")
    cogmatrix_session.end_session(ended_at)
    progress.done(END_SESSION, url=cogmatrix_session.url)


def _results(pending: PendingSession) -> dict[str, Path]:
    # The SDK saves every attempted path, including exported camera files.
    return {
        name: path
        for name, path in pending.record.files.items()
        if path.parent != pending.directory / "camera"
    }


def upload_results(cogmatrix_session: PendingSession, progress: Progress) -> None:
    """Upload the files the experiment listed."""
    files = _results(cogmatrix_session)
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
    files = {f"camera-{path.name}": path for path in exports}
    missing = [
        name
        for name, path in cogmatrix_session.record.files.items()
        if path.parent == cogmatrix_session.directory / "camera" and name not in files
    ]
    queue_files(cogmatrix_session, files)
    try:
        cogmatrix_session.upload(
            files, on_progress=lambda sent: progress.advance(UPLOAD_VIDEO, sent)
        )
    finally:
        # Only the SDK acknowledges individual files. Keep every unconfirmed export.
        for name, path in files.items():
            if name not in cogmatrix_session.record.files:
                path.unlink(missing_ok=True)
    if missing:
        raise ExportError(f"missing camera exports: {', '.join(missing)}")
    for segment in session_data.camera_video.segments:
        segment.unlink(missing_ok=True)
    session_data.camera_video = None
    session_data.save(cogmatrix_session.directory)
    progress.done(UPLOAD_VIDEO)
