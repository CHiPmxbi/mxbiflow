"""``python -m mxbiflow.cogsoma upload``: what a person runs after an upload to CogMatrix failed.

It does the :mod:`.steps` again from what is on the rig
(:mod:`cogmatrix.pending_session`, :mod:`.session_data`). It also ends the session of a
run that never ended, because the rig lost power or the process was killed, as
``aborted``.
"""

import sys
from pathlib import Path

from cogmatrix import ExperimentSessionStatus
from cogmatrix.pending_session import PendingSession, SessionInUse

from ...infra.progress import Progress
from ..camera.mediamtx import RECORDINGS_DIR
from .session_data import SessionData, get_cogmatrix_state_path
from .steps import complete, complete_aborted, export_camera_video


def list_runs() -> None:
    """Print the runs that CogMatrix does not have completely, and why."""
    directories = _directories()
    if not directories:
        print("CogMatrix has every run of this experiment.")
        return
    for directory in directories:
        print(f"{directory.name}  {_describe(directory)}")
    print("\nUpload one with: uv run python -m mxbiflow.cogsoma upload <run>")


def upload_run(name: str) -> None:
    """Upload what CogMatrix lacks of the run ``name``; exits with 1 when it fails."""
    directory = next((d for d in _directories() if d.name == name), None)
    if directory is None:
        sys.exit(f"There is no run {name} to upload.")
    try:
        cogmatrix_session, session_data = _load_locked(directory)
    except SessionInUse:
        sys.exit(f"Run {name} is still running.")
    except (OSError, ValueError) as error:
        sys.exit(f"Cannot read the record in {directory}: {error}")
    if cogmatrix_session.record.ended_at is None:
        _save_aborted(cogmatrix_session, session_data)
    progress = Progress()
    progress.on_change(lambda: _print_step(progress))
    try:
        if cogmatrix_session.record.status is ExperimentSessionStatus.aborted:
            complete_aborted(cogmatrix_session, progress)
        else:
            export_camera_video(cogmatrix_session, session_data, progress)
            complete(cogmatrix_session, session_data, progress)
    except Exception as error:  # noqa: BLE001 - told to the person at the terminal
        cogmatrix_session.save_error(error)
        sys.exit(f"Not uploaded: {cogmatrix_session.record.error}")
    finally:
        cogmatrix_session.release()
    print(f"CogMatrix has run {name}.")


def _directories() -> list[Path]:
    records = get_cogmatrix_state_path()
    if not records.is_dir():
        return []
    return sorted(d for d in records.iterdir() if d.is_dir())


def _load_locked(directory: Path) -> tuple[PendingSession, SessionData]:
    cogmatrix_session = PendingSession.load(directory)
    session_data = SessionData.load(directory)
    cogmatrix_session.lock()
    return cogmatrix_session, session_data


def _describe(directory: Path) -> str:
    try:
        cogmatrix_session, _ = _load_locked(directory)
    except SessionInUse:
        return "is still running"
    except (OSError, ValueError) as error:
        return f"has an unreadable record: {error}"
    cogmatrix_session.release()
    record = cogmatrix_session.record
    if record.ended_at is None:
        return (
            f"{record.title}: never ended, the device lost power or the program "
            "was killed; uploading ends it as aborted, without its data"
        )
    return f"{record.title}: {record.error or 'the upload was interrupted'}"


def _save_aborted(cogmatrix_session: PendingSession, session_data: SessionData) -> None:
    """Record the session as aborted, at its last data write."""
    started = cogmatrix_session.record.started_at
    ended = max(session_data.last_write() or started, started)
    cogmatrix_session.save_end(ended, ExperimentSessionStatus.aborted)
    print(
        f"Run {cogmatrix_session.directory.name} never ended. Last data written: "
        f"{ended.astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')}.\n"
        f"Its session ends as aborted. Its data is not uploaded and stays here:\n"
        f"{session_data.places()}\n"
        f"A camera recording is in {RECORDINGS_DIR}, where MediaMTX deletes old ones."
    )


def _print_step(progress: Progress) -> None:
    for now in progress.steps:
        if now.state == "running" and now.done == 0:
            print(f"{now.step.label} ...")
