"""``python -m mxbiflow.cogsoma upload``: what a person runs after an upload to CogMatrix failed.

It does the ``.steps`` again from what is on the rig
(``cogmatrix.pending_session``, ``.session_data``). A run without a saved end time remains on disk.
"""

import sys
from pathlib import Path

from cogmatrix import ExperimentSessionStatus
from cogmatrix.pending_session import PendingSession, SessionInUse

from ...infra.progress import Progress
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
        cogmatrix_session.release()
        sys.exit(f"Run {name} has no saved end time. Kept locally.")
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
        return f"{record.title}: no saved end time. Kept locally."
    return f"{record.title}: {record.error or 'the upload was interrupted'}"


def _print_step(progress: Progress) -> None:
    for now in progress.steps:
        if now.state == "running" and now.done == 0:
            print(f"{now.step.label} ...")
