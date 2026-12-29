"""``python -m mxbiflow.cogsoma upload``: what a person runs after an upload to CogMatrix failed.

It does the ``.steps`` again from what is on the rig
(``cogmatrix.pending_session``, ``.session_data``). A run without a saved end time remains on disk.
"""

import sys
from pathlib import Path

from cogmatrix.pending_session import PendingSession, SessionInUse

from ...infra.progress import Progress
from ..camera.service import EXPORT_VIDEO
from .assets import files_by_asset
from .session_data import SessionData, get_cogmatrix_state_path
from .steps import END_SESSION, complete, end_session, export_camera_video, queue_files


def list_runs() -> None:
    """List retained sessions and outstanding local work."""
    directories = _directories()
    if not directories:
        print("No recorded sessions on this rig.")
        return
    for directory in directories:
        print(f"{directory.name}  {_describe(directory)}")
    print("\nUpload one with: uv run python -m mxbiflow.cogsoma upload <run>")


def upload_run(name: str, files: tuple[Path, ...] = ()) -> None:
    """Retry the saved end and files, optionally appending new paths."""
    directory = next((d for d in _directories() if d.name == name), None)
    if directory is None:
        sys.exit(f"There is no run {name} to upload.")
    try:
        cogmatrix_session, session_data = _load_locked(directory)
    except SessionInUse:
        sys.exit(f"Run {name} is still running.")
    except (OSError, ValueError) as error:
        sys.exit(f"Cannot read the record in {directory}: {error}")
    record = cogmatrix_session.record
    if record.ended_at is None and not (
        record.created is True and (files or record.files)
    ):
        cogmatrix_session.release()
        sys.exit(f"Run {name} has no saved end time. Kept locally.")
    progress = Progress()
    progress.on_change(lambda: _print_step(progress))
    try:
        if not cogmatrix_session.record.created:
            cogmatrix_session.create_session()
        if record.ended_at is not None and not record.ended:
            with progress.step(END_SESSION):
                end_session(cogmatrix_session, progress)
        if files:
            for path in files:
                if not (session_data.data_root / path).is_file():
                    raise ValueError(f"missing file: {path}")
            queue_files(cogmatrix_session, files_by_asset(session_data, files))
        if session_data.camera_video is not None and not session_data.exported:
            with progress.step(EXPORT_VIDEO):
                export_camera_video(cogmatrix_session, session_data, progress)
        complete(cogmatrix_session, session_data, progress)
    except Exception as error:  # noqa: BLE001 - told to the person at the terminal
        cogmatrix_session.save_error(error)
        sys.exit(f"Not uploaded: {cogmatrix_session.record.error}")
    finally:
        cogmatrix_session.release()
    print(f"No pending transfers for {name}.")
    if record.ended_at is None:
        print("No saved end time. The experiment status was not changed.")


def _directories() -> list[Path]:
    records = get_cogmatrix_state_path()
    if not records.is_dir():
        return []
    return sorted(d for d in records.iterdir() if d.is_dir())


def _load_locked(directory: Path) -> tuple[PendingSession, SessionData]:
    pending = PendingSession.load(directory)
    pending.lock()
    try:
        # A previous holder may have saved an acknowledgement before we acquired the lock.
        pending.record = PendingSession.load(directory).record
        return pending, SessionData.load(directory)
    except BaseException:
        pending.release()
        raise


def _describe(directory: Path) -> str:
    try:
        cogmatrix_session, data = _load_locked(directory)
    except SessionInUse:
        return "is still running"
    except (OSError, ValueError) as error:
        return f"has an unreadable record: {error}"
    cogmatrix_session.release()
    record = cogmatrix_session.record
    if record.ended_at is None:
        return f"{record.title}: no saved end time. Kept locally."
    outstanding = not record.ended or record.files or data.camera_video is not None
    status = record.error or (
        "retry pending" if outstanding else "no pending transfers"
    )
    return f"{record.title}: {status}"


def _print_step(progress: Progress) -> None:
    for now in progress.steps:
        if now.state == "running" and now.done == 0:
            print(f"{now.step.label} ...")
