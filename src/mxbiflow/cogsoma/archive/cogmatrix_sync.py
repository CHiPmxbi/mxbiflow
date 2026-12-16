"""Record each run in CogMatrix: a session at start, its data assets at the end (#172).

Only an experiment whose ``main`` opens :class:`~mxbiflow.cogsoma.cogmatrix.CogMatrix`
is recorded (#290, #350), and only the data files it names there upload, with the
session snapshot, which every recorded run uploads.

The node writes as itself with the CogMatrix token cogmoteGO serves on loopback
(``cogmatrix.auth.CogmoteTokenAuth``). The run's configuration names the
endpoint, the protocol, the storage repository and the operator
(:class:`~mxbiflow.cogsoma.config.cogmote_config.CogMatrixTarget`); all its
subjects are the session's subjects. CogMatrix links the session to the device
of the token, which an administrator must have created; until then every sync
fails with ``UnregisteredDeviceError`` and the record waits for the next start.
Every step is kept in a local record under ``.mxbiflow/state/cogmatrix/`` until
CogMatrix has it, so a run that started offline or whose uploads failed is
completed at the next start.

The node registers as an uploader of the session when it creates it and
uploads with ``sessions.upload_data`` (#216): the snapshot and every animal's and
stage's copy of the data files the experiment named, which the record keeps from
the start, with the list kept open, then the camera recordings (#195), closing
it. CogMatrix skips what it already has, so a retry uploads only the rest, and
marks the session's data complete once every file arrived.

A camera video is exported to standard MP4 inside the record's directory before it
is uploaded (#245), which needs MediaMTX's playback server. A failure keeps the
segments and retries from them at the next start; once the record says exported,
a retry only uploads. MediaMTX's segments are deleted once CogMatrix has the
exports; one that MediaMTX's retention already removed is skipped.

A run that never ended, because the rig lost power or the process died (#193),
is ended as ``aborted`` at the next start, at its last data write, with the
files it named.

A completed run also uploads where each subject's next run starts,
``subject-configs.json`` keyed by subject ID (#307), for the record; CogMatrix
does not interpret it.

:meth:`CogMatrixSync.finish` reports its progress as run end steps
(:class:`~mxbiflow.cogsoma.report.run_end.RunEnd`), recordings in bytes.
"""

import json
import shutil
from collections.abc import Callable, Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path
from typing import Any
from urllib.parse import urljoin
from uuid import UUID

import httpx
from cogmatrix import (
    CodeVersion,
    CogMatrixClient,
    EndExperimentSessionInput,
    ExperimentSessionStatus,
    UnregisteredDeviceError,
)
from cogmatrix.auth import CogmoteTokenAuth
from cogmatrix.git import code_version
from cogmatrix.transfer import STORAGE_TIMEOUT
from pydantic import BaseModel, ConfigDict, Field

from ...core.path import get_base_path, get_internal_state_path
from ...infra.data_logger import DataFile
from ...models.session import Session
from ...utils.logger import logger
from ..config.cogmote_config import CogMatrixTarget, CogmoteConfigError
from ..report.run_end import (
    COGMATRIX_STEPS,
    RunEnd,
    RunEndStep,
)
from .camera_recording import CameraVideo, export_recording

SNAPSHOT_ASSET = "session.json"
"""The asset of the session snapshot, which every run uploads."""

SUBJECT_CONFIGS_ASSET = "subject-configs.json"
"""The asset of a completed run's subject configurations, by subject ID (#307)."""

type ClientFactory = Callable[[str, httpx.Client], CogMatrixClient]
"""Builds a client for the endpoint that sends file bytes with the given storage client."""


def cogmote_client(endpoint: str, storage: httpx.Client) -> CogMatrixClient:
    return CogMatrixClient(
        endpoint, auth=CogmoteTokenAuth(endpoint), storage_client=storage
    )


def session_url(endpoint: str, session_id: str) -> str:
    """The session in the CogMatrix web app, served next to its GraphQL endpoint."""
    return urljoin(endpoint, f"/sessions?session={session_id}")


class UploadRecord(BaseModel):
    """What CogMatrix still lacks of one run.

    Unknown fields are refused: a record in another format is kept, rather than
    completed without the files it names.
    """

    model_config = ConfigDict(extra="forbid")

    target: CogMatrixTarget
    code: CodeVersion
    started_at: datetime
    title: str
    notes: str | None = None
    data_root: Path
    data_path: Path
    session_id: str | None = None
    ended_at: datetime | None = None
    status: ExperimentSessionStatus = ExperimentSessionStatus.completed
    ended: bool = False
    registered: bool = False
    """The node is an uploader of the session, so CogMatrix waits for its files."""
    data_files: tuple[str, ...]
    """The names of the files to upload from every stage's data directory."""
    run_files: dict[str, Path] = Field(default_factory=dict)
    """The files the run itself adds at its end, by asset name."""
    camera_video: CameraVideo | None = None
    exported: bool = False
    """The exports of ``camera_video`` are complete in the record's directory."""


def get_cogmatrix_state_path() -> Path:
    return get_internal_state_path() / "cogmatrix"


class CogMatrixSync:
    """Creates the run's CogMatrix session, ends it and uploads its results."""

    def __init__(
        self,
        *,
        records_dir: Path | None = None,
        client_factory: ClientFactory = cogmote_client,
    ) -> None:
        self._records_dir = records_dir or get_cogmatrix_state_path()
        self._client_factory = client_factory
        self._current_record_dir: Path | None = None

    @property
    def has_session(self) -> bool:
        """The current run is in CogMatrix, so :meth:`finish` has steps to report."""
        return self._current_record_dir is not None

    def retry_pending(self) -> None:
        """Complete the runs that earlier starts left unfinished.

        Runs that never ended are ended as aborted first (#193).
        """
        if not self._records_dir.is_dir():
            return
        for record_dir in sorted(self._records_dir.iterdir()):
            if record_dir.is_dir() and record_dir != self._current_record_dir:
                _end_abandoned(record_dir)
                self._sync(record_dir)

    def start(
        self,
        session: Session,
        *,
        target: CogMatrixTarget,
        title: str,
        uploads: Sequence[DataFile],
    ) -> None:
        """Record the started run and create its CogMatrix session.

        ``uploads`` are the data files to upload, of every animal and stage. Raises
        :class:`~mxbiflow.cogsoma.config.cogmote_config.CogmoteConfigError` when
        the experiment has no git version.
        """
        try:
            code = code_version(get_base_path())
        except Exception as error:
            raise CogmoteConfigError(
                f"cannot record the run in CogMatrix: the experiment has no git "
                f"version: {error}"
            ) from error
        if (
            session.start_at is None
            or session.data_path is None
            or session.data_root is None
        ):
            raise RuntimeError("Session is not started")
        record = UploadRecord(
            target=target,
            code=code,
            started_at=_milliseconds(session.start_at),
            title=title,
            notes=session.note or None,
            data_root=session.data_root,
            data_path=session.data_path,
            data_files=tuple(file.filename for file in uploads),
        )
        record_dir = self._records_dir / str(session.data_path).replace("/", "-")
        _save(record_dir, record)
        self._current_record_dir = record_dir
        self._sync(record_dir)

    def finish(
        self,
        session: Session,
        *,
        aborted: bool = False,
        camera_video: CameraVideo | None = None,
        subject_configs: dict[str, Any] | None = None,
        steps: RunEnd | None = None,
    ) -> None:
        """End the run's CogMatrix session and upload its results and camera video.

        ``subject_configs``, where each subject's next run starts by subject ID,
        upload as ``subject-configs.json``. The camera video's
        segments are deleted once uploaded. ``steps`` receives the progress.
        """
        record_dir = self._current_record_dir
        if record_dir is None:
            return
        record = _load(record_dir)
        record.ended_at = _milliseconds(session.end_at or datetime.now(UTC))
        record.status = (
            ExperimentSessionStatus.aborted
            if aborted
            else ExperimentSessionStatus.completed
        )
        _add_json(record_dir, record, SNAPSHOT_ASSET, session.snapshot())
        if subject_configs is not None:
            _add_json(record_dir, record, SUBJECT_CONFIGS_ASSET, subject_configs)
        record.camera_video = camera_video
        _save(record_dir, record)
        self._sync(record_dir, steps)
        self._current_record_dir = None

    def _sync(self, record_dir: Path, steps: RunEnd | None = None) -> bool:
        """Push what CogMatrix lacks; True when the run is complete and forgotten."""
        try:
            record = _load(record_dir)
        except (OSError, ValueError) as error:
            logger.warning("unreadable CogMatrix record %s: %s", record_dir, error)
            return False
        sent: int | None = None  # camera video bytes, counted once their upload starts

        def count_sent(response: httpx.Response) -> None:
            nonlocal sent
            if sent is None or response.request.method != "PUT":
                return
            if response.is_success and steps is not None:
                sent += int(response.request.headers.get("Content-Length", 0))
                steps.progress(RunEndStep.UPLOAD_RECORDING, sent)

        try:
            with (
                httpx.Client(
                    timeout=STORAGE_TIMEOUT, event_hooks={"response": [count_sent]}
                ) as storage,
                self._client_factory(record.target.url, storage) as client,
            ):
                if steps is not None:
                    steps.start(RunEndStep.END_SESSION)
                if record.session_id is None:
                    created = client.sessions.create_from_device(
                        _device_config(record.target),
                        protocol_id=record.target.protocol_id,
                        code=record.code,
                        started_at=record.started_at,
                        title=record.title,
                        notes=record.notes,
                    )
                    record.session_id = str(created.id)
                    _save(record_dir, record)
                    logger.info("CogMatrix session %s created", record.session_id)
                session_id = UUID(record.session_id)
                if not record.registered:
                    client.sessions.upload_data(session_id, [], complete=False)
                    record.registered = True
                    _save(record_dir, record)
                if record.ended_at is None:
                    return False
                if not record.ended:
                    end = EndExperimentSessionInput(
                        id=session_id,
                        status=record.status,
                        # CogMatrix needs the end strictly after the start; a run
                        # that died before writing anything ends at its start.
                        ended_at=max(
                            record.ended_at,
                            record.started_at + timedelta(milliseconds=1),
                        ),
                    )
                    client.sessions.end(end)
                    record.ended = True
                    _save(record_dir, record)
                if steps is not None:
                    steps.done(
                        RunEndStep.END_SESSION,
                        url=session_url(record.target.url, record.session_id),
                    )
                files = _result_files(record)
                if steps is not None:
                    steps.start(RunEndStep.UPLOAD_RESULTS, done=0, total=len(files))
                repository_id = record.target.repository_id
                client.sessions.upload_data(
                    session_id,
                    files,
                    repository_id=repository_id,
                    complete=False,
                )
                if steps is not None:
                    steps.progress(RunEndStep.UPLOAD_RESULTS, len(files))
                    steps.done(RunEndStep.UPLOAD_RESULTS)
                exports = record_dir / "camera"
                if record.camera_video is not None and not record.exported:
                    _export(record.camera_video, exports, steps)
                    record.exported = True
                    _save(record_dir, record)
                if steps is not None:
                    steps.done(RunEndStep.EXPORT_RECORDING)
                recordings = sorted(exports.iterdir()) if exports.is_dir() else []
                if steps is not None:
                    total = sum(f.stat().st_size for f in recordings)
                    steps.start(
                        RunEndStep.UPLOAD_RECORDING, done=0, total=total, unit=True
                    )
                    sent = 0
                client.sessions.upload_data(
                    session_id,
                    {f"camera-{f.name}": f for f in recordings},
                    repository_id=repository_id,
                )
                if record.camera_video is not None:
                    for segment in record.camera_video.segments:
                        segment.unlink(missing_ok=True)
                if steps is not None:
                    steps.done(RunEndStep.UPLOAD_RECORDING)
        except Exception as error:  # noqa: BLE001 - kept for the next start
            if isinstance(error, UnregisteredDeviceError):
                logger.error(
                    "CogMatrix sync of %s deferred: an administrator must create "
                    "this rig's device in CogMatrix: %s",
                    record_dir.name,
                    error,
                )
            else:
                logger.warning(
                    "CogMatrix sync of %s deferred: %s", record_dir.name, error
                )
            if steps is not None:
                steps.fail(COGMATRIX_STEPS, _reason(error), retry=True)
            return False
        shutil.rmtree(record_dir)
        logger.info("CogMatrix session %s complete", record.session_id)
        return True


def _export(camera_video: CameraVideo, exports: Path, steps: RunEnd | None) -> None:
    if steps is None:
        export_recording(camera_video, exports)
        return
    total = sum(s.stat().st_size for s in camera_video.segments if s.is_file())
    steps.start(RunEndStep.EXPORT_RECORDING, done=0, total=total, unit=True)
    written = 0

    def count_written(size: int) -> None:
        nonlocal written
        written += size
        steps.progress(RunEndStep.EXPORT_RECORDING, written)

    export_recording(camera_video, exports, on_bytes=count_written)


def _end_abandoned(record_dir: Path) -> None:
    """End a run that no process ended as aborted, with the files it named."""
    try:
        record = _load(record_dir)
    except (OSError, ValueError) as error:
        logger.warning("unreadable CogMatrix record %s: %s", record_dir, error)
        return
    if record.ended_at is not None:
        return
    written = record.data_root.glob(f"*/{record.data_path}/*/*")
    last = max((p.stat().st_mtime for p in written if p.is_file()), default=None)
    ended = datetime.fromtimestamp(last, UTC) if last else record.started_at
    record.ended_at = _milliseconds(max(ended, record.started_at))
    record.status = ExperimentSessionStatus.aborted
    _save(record_dir, record)
    logger.info("run %s never ended; ending it as aborted", record_dir.name)


def _add_json(
    record_dir: Path, record: UploadRecord, name: str, data: dict[str, Any]
) -> None:
    """Write ``data`` into the record's directory, to upload as ``name``."""
    path = record_dir / name
    path.write_text(json.dumps(data, ensure_ascii=False, indent=2), encoding="utf-8")
    record.run_files[name] = path


def _result_files(record: UploadRecord) -> dict[str, Path]:
    """The files that upload with the results, by asset name.

    A stage's file is at ``<data root>/<animal>/<data path>/<stage>/<file>``. The
    session already fixes the date and number in the data path, so its asset is
    ``<animal>/<stage>/<file>``, with ``/`` on every system.
    """
    files: dict[str, Path] = {}
    for name in record.data_files:
        found = sorted(record.data_root.glob(f"*/{record.data_path}/*/{name}"))
        if not found:
            logger.warning("the run has no %s to upload", name)
        for path in found:
            animal = path.relative_to(record.data_root).parts[0]
            files[f"{animal}/{path.parent.name}/{name}"] = path
    return files | record.run_files


def _reason(error: Exception) -> str:
    return str(error) or type(error).__name__


def _milliseconds(moment: datetime) -> datetime:
    # CogMatrix timestamps have millisecond precision.
    return moment.replace(microsecond=moment.microsecond // 1000 * 1000)


def _device_config(target: CogMatrixTarget) -> dict[str, Any]:
    """The part of cogmote's former device configuration the CogMatrix client reads."""
    return {
        "operator": target.operator.model_dump(),
        "experiment": {"subjects": [{"id": str(id)} for id in target.subject_ids]},
    }


def _save(record_dir: Path, record: UploadRecord) -> None:
    record_dir.mkdir(parents=True, exist_ok=True)
    tmp = record_dir / "run.json.tmp"
    tmp.write_text(record.model_dump_json(indent=2), encoding="utf-8")
    tmp.replace(record_dir / "run.json")


def _load(record_dir: Path) -> UploadRecord:
    return UploadRecord.model_validate_json(
        (record_dir / "run.json").read_text(encoding="utf-8")
    )
