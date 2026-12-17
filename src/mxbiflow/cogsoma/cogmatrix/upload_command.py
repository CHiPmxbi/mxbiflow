"""``python -m mxbiflow.cogsoma upload``: what a person runs after an upload to CogMatrix failed.

It is apart from running an experiment: both only share the record on the rig and its
upload (:mod:`.recorded_run`). It also ends the session of a run that never ended,
because the rig lost power or the process was killed (#193), as ``aborted``.
"""

import sys
from datetime import UTC, datetime
from pathlib import Path

from cogmatrix import ExperimentSessionStatus

from ...infra.progress import Progress
from ..camera.mediamtx import RECORDINGS_DIR
from .recorded_run import (
    ClientFactory,
    RecordedRun,
    RunInUse,
    UploadRecord,
    cogmote_client,
    get_cogmatrix_state_path,
)


def list_runs(records_dir: Path | None = None) -> None:
    """Print the runs that CogMatrix does not have completely, and why."""
    directories = _directories(records_dir or get_cogmatrix_state_path())
    if not directories:
        print("CogMatrix has every run of this experiment.")
        return
    for directory in directories:
        print(f"{directory.name}  {_describe(directory)}")
    print("\nUpload one with: uv run python -m mxbiflow.cogsoma upload <run>")


def upload_run(
    name: str,
    *,
    records_dir: Path | None = None,
    client_factory: ClientFactory = cogmote_client,
) -> None:
    """Upload what CogMatrix lacks of the run ``name``; exits with 1 when it fails."""
    directories = _directories(records_dir or get_cogmatrix_state_path())
    directory = next((d for d in directories if d.name == name), None)
    if directory is None:
        sys.exit(f"There is no run {name} to upload.")
    try:
        run = RecordedRun.load(directory, client_factory=client_factory)
        run.lock()
    except RunInUse as error:
        sys.exit(f"{error}.")
    except (OSError, ValueError) as error:
        sys.exit(f"Cannot read the record {directory / 'run.json'}: {error}")
    if run.record.ended_at is None:
        _save_aborted(run)
    progress = Progress()
    progress.on_change(lambda: _print_step(progress))
    try:
        if run.record.status is ExperimentSessionStatus.aborted:
            run.create_session()
            run.end_session(progress)
        else:
            run.export(progress)
            run.complete(progress)
        run.forget()
    except Exception as error:  # noqa: BLE001 - told to the person at the terminal
        run.record.error = str(error) or type(error).__name__
        run.save()
        sys.exit(f"Not uploaded: {run.record.error}")
    finally:
        run.release()
    print(f"CogMatrix has run {name}.")


def _directories(records_dir: Path) -> list[Path]:
    if not records_dir.is_dir():
        return []
    return sorted(d for d in records_dir.iterdir() if d.is_dir())


def _describe(directory: Path) -> str:
    try:
        run = RecordedRun.load(directory)
        run.lock()
    except RunInUse:
        return "is still running"
    except (OSError, ValueError) as error:
        return f"has an unreadable record: {error}"
    run.release()
    if run.record.ended_at is None:
        return (
            f"{run.record.title}: never ended, the device lost power or the program "
            "was killed; uploading ends it as aborted, without its data"
        )
    return f"{run.record.title}: {run.record.error or 'the upload was interrupted'}"


def _save_aborted(run: RecordedRun) -> None:
    """Record the run as aborted, at its last data write."""
    record = run.record
    ended = _last_write(record)
    run.save_end(max(ended, record.started_at), ExperimentSessionStatus.aborted)
    print(
        f"Run {run.name} never ended. Last data written: "
        f"{ended.astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')}.\n"
        f"Its session ends as aborted. Its data is not uploaded and stays here:\n"
        f"{record.data_root / record.data_path}\n"
        f"{record.data_root / '<animal>' / record.data_path}\n"
        f"A camera recording is in {RECORDINGS_DIR}, where MediaMTX deletes old ones."
    )


def _last_write(record: UploadRecord) -> datetime:
    written = (
        *record.data_root.glob(f"{record.data_path}/*"),
        *record.data_root.glob(f"*/{record.data_path}/*/*"),
    )
    last = max((p.stat().st_mtime for p in written if p.is_file()), default=None)
    return datetime.fromtimestamp(last, UTC) if last else record.started_at


def _print_step(progress: Progress) -> None:
    for now in progress.steps:
        if now.state == "running" and now.done == 0:
            print(f"{now.step.label} ...")
