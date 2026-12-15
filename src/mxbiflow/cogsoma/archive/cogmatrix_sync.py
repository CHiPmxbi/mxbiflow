"""Record each run in CogMatrix: a session at start, its data assets at the end (#172).

Only an experiment that declares a CogMatrix session (``run_experiment(cogmatrix_session=CogMatrixSession())``,
#290) is recorded, and only the files it names upload: a ``DataLogger(upload=True)``
file, ``MXBIFlow.upload_file``, and the session snapshot, which every recorded
run uploads.

The node writes as itself with the CogMatrix token cogmoteGO serves on loopback
(``cogmatrix.auth.CogmoteTokenAuth``). The cogmote ``mxbi`` config names the
endpoint, the protocol, the storage repository and the operator; all its
subjects are the session's subjects. CogMatrix links the session to the device
of the token, which an administrator must have created; until then every sync
fails with ``UnregisteredDeviceError`` and the record waits for the next start. Every step is kept in a local record under
``.mxbiflow/state/cogmatrix/`` until CogMatrix has it, so a run that started
offline or whose uploads failed is completed at the next start.

The node registers as an uploader of the session when it creates it and
uploads with ``sessions.upload_data`` (#216): the snapshot and the files the
experiment named (``MXBIFlow.upload_file``, kept in the record as soon as they
are named) with the list kept open, then the camera recordings (#195), closing it. CogMatrix skips what it
already has, so a retry uploads only the rest, and marks the session's data
complete once every file arrived.

A camera video is exported to standard MP4 inside the record's directory before it
is uploaded (#245), which needs MediaMTX's playback server. A failure keeps the
segments and retries from them at the next start; once the record says exported,
a retry only uploads. MediaMTX's segments are deleted once CogMatrix has the
exports; one that MediaMTX's retention already removed is skipped.

A run that never ended, because the rig lost power or the process died (#193),
is ended as ``aborted`` at the next start, at its last result write, with the
files it named.

A completed run also uploads the configurations it wrote back to cogmote,
``subject-configs.json`` keyed by subject ID (#307), for the record; CogMatrix
does not interpret it.

:meth:`CogMatrixSync.finish` reports its progress as run end steps
(:class:`~mxbiflow.cogsoma.report.run_end.RunEnd`), recordings in bytes.
"""

import json
import shutil
from collections.abc import Callable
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
from pydantic import BaseModel, Field, JsonValue
from pymotego import Client

from ...core.path import get_base_path, get_internal_state_path
from ...models.session import SNAPSHOT_ASSET, SUBJECT_CONFIGS_ASSET, Session
from ...utils.logger import logger
from ..config.cogmote_config import CogmoteConfigError
from ..dto.cogmatrix import CogMatrixSession
from ..dto.cogmote import ExperimentSubject
from ..report.run_end import (
    COGMATRIX_STEPS,
    RunEnd,
    RunEndStep,
)
from .camera_recording import CameraVideo, export_recording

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
    """What CogMatrix still lacks of one run."""

    endpoint: str
    config: dict[str, JsonValue]
    code: CodeVersion
    started_at: datetime
    title: str
    notes: str | None = None
    data_root: str | None = None
    data_path: str | None = None
    session_id: str | None = None
    ended_at: datetime | None = None
    status: ExperimentSessionStatus = ExperimentSessionStatus.completed
    ended: bool = False
    registered: bool = False
    """The node is an uploader of the session, so CogMatrix waits for its files."""
    files: list[str] = Field(default_factory=list)
    named_files: dict[str, str] = Field(default_factory=dict)
    """Files the experiment named, by asset name."""
    subject_configs: str | None = None
    """The file of the configurations a completed run wrote back."""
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
        read_config: Callable[[], dict[str, JsonValue]] = lambda: Client().get_config(),
    ) -> None:
        self._records_dir = records_dir or get_cogmatrix_state_path()
        self._client_factory = client_factory
        self._read_config = read_config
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

    def start(self, session: Session, cogmatrix_session: CogMatrixSession) -> None:
        """Record the started run and create its CogMatrix session.

        ``cogmatrix_session`` is the experiment's declaration, so a run that
        cannot be recorded does not start. Raises
        :class:`~mxbiflow.cogsoma.config.cogmote_config.CogmoteConfigError` when
        the cogmote config cannot be read or has no experiment or CogMatrix
        section, when the experiment has no git version, or when an animal of
        the run is not a subject of the cogmote experiment.
        """
        try:
            config = self._read_config()
        except Exception as error:
            raise CogmoteConfigError(
                f"cannot record the run in CogMatrix: cannot read the cogmote "
                f"config: {error}"
            ) from error
        experiment = config.get("experiment")
        cogmatrix = config.get("cogmatrix")
        if not isinstance(experiment, dict) or not isinstance(cogmatrix, dict):
            raise CogmoteConfigError(
                "cannot record the run in CogMatrix: the cogmote config has no "
                "experiment or cogmatrix section"
            )
        try:
            code = code_version(get_base_path())
        except Exception as error:
            raise CogmoteConfigError(
                f"cannot record the run in CogMatrix: the experiment has no git "
                f"version: {error}"
            ) from error
        if session.start_at is None or session.data_path is None:
            raise RuntimeError("Session is not started")
        ids = [subject.name for subject in _subjects(config)]
        strangers = sorted(set(session.animals) - set(ids))
        if strangers:
            raise CogmoteConfigError(
                f"{', '.join(strangers)} not among the subjects of the cogmote "
                f"experiment: {', '.join(ids)}"
            )

        record = UploadRecord(
            endpoint=str(cogmatrix["url"]),
            config=config,
            code=code,
            started_at=_milliseconds(session.start_at),
            title=(
                cogmatrix_session.title
                or f"{session.device_name} session {session.session_id}"
            ),
            notes=session.note or None,
            data_root=str(session.data_root) if session.data_root else None,
            data_path=str(session.data_path) if session.data_path else None,
        )
        record_dir = self._records_dir / str(session.data_path).replace("/", "-")
        _save(record_dir, record)
        self._current_record_dir = record_dir
        session.on_upload(self._keep_named_file)
        self._sync(record_dir)

    def _keep_named_file(self, name: str, path: Path) -> None:
        if self._current_record_dir is None:
            logger.warning("%s named after the run ended; not uploaded", path)
            return
        record = _load(self._current_record_dir)
        record.named_files[name] = str(path)
        _save(self._current_record_dir, record)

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

        ``subject_configs``, the configurations a completed run wrote back by
        subject ID, upload as ``subject-configs.json``. The camera video's
        segments are deleted once uploaded. ``steps`` receives the progress.
        """
        record_dir = self._current_record_dir
        if record_dir is None:
            return
        record = _load(record_dir)
        snapshot = record_dir / "session.json"
        snapshot.write_text(
            json.dumps(session.snapshot(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        record.ended_at = _milliseconds(session.end_at or datetime.now(UTC))
        record.status = (
            ExperimentSessionStatus.aborted
            if aborted
            else ExperimentSessionStatus.completed
        )
        record.files = [str(snapshot)]
        if subject_configs is not None:
            configs = record_dir / SUBJECT_CONFIGS_ASSET
            configs.write_text(
                json.dumps(subject_configs, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            record.subject_configs = str(configs)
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
                self._client_factory(record.endpoint, storage) as client,
            ):
                if steps is not None:
                    steps.start(RunEndStep.END_SESSION)
                if record.session_id is None:
                    created = client.sessions.create_from_device(
                        record.config,
                        protocol_id=_protocol_id(record.config),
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
                        url=session_url(record.endpoint, record.session_id),
                    )
                files = _result_files(record)
                if steps is not None:
                    steps.start(RunEndStep.UPLOAD_RESULTS, done=0, total=len(files))
                repository_id = _repository_id(record.config)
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
    results: list[Path] = []
    if record.data_root is not None and record.data_path is not None:
        # <data root>/<animal>/<data path>/<stage>/result.jsonl
        results = sorted(
            Path(record.data_root).glob(f"*/{record.data_path}/*/result.jsonl")
        )
    named = [p for p in map(Path, record.named_files.values()) if p.is_file()]
    last = max((p.stat().st_mtime for p in [*results, *named]), default=None)
    ended = datetime.fromtimestamp(last, UTC) if last else record.started_at
    record.ended_at = _milliseconds(max(ended, record.started_at))
    record.status = ExperimentSessionStatus.aborted
    _save(record_dir, record)
    logger.info("run %s never ended; ending it as aborted", record_dir.name)


def _result_files(record: UploadRecord) -> dict[str, Path]:
    """The files that upload with the results, by asset name; gone ones are skipped."""
    files = {name: Path(file) for name, file in record.named_files.items()}
    for snapshot in record.files:
        files[SNAPSHOT_ASSET] = Path(snapshot)
    if record.subject_configs is not None:
        files[SUBJECT_CONFIGS_ASSET] = Path(record.subject_configs)
    for name, path in list(files.items()):
        if not path.is_file():
            logger.warning("%s named for upload is gone: %s", name, path)
            del files[name]
    return files


def _reason(error: Exception) -> str:
    return str(error) or type(error).__name__


def _milliseconds(moment: datetime) -> datetime:
    # CogMatrix timestamps have millisecond precision.
    return moment.replace(microsecond=moment.microsecond // 1000 * 1000)


def _experiment(config: dict[str, JsonValue]) -> dict[str, Any]:
    experiment = config["experiment"]
    assert isinstance(experiment, dict)
    return experiment


def _subjects(config: dict[str, JsonValue]) -> list[ExperimentSubject]:
    return [
        ExperimentSubject.model_validate(subject)
        for subject in _experiment(config).get("subjects", [])
    ]


def _protocol_id(config: dict[str, JsonValue]) -> UUID:
    return UUID(str(_experiment(config)["protocol"]["id"]))


def _repository_id(config: dict[str, JsonValue]) -> UUID:
    return UUID(str(_experiment(config)["repository"]["id"]))


def _save(record_dir: Path, record: UploadRecord) -> None:
    record_dir.mkdir(parents=True, exist_ok=True)
    tmp = record_dir / "run.json.tmp"
    tmp.write_text(record.model_dump_json(indent=2), encoding="utf-8")
    tmp.replace(record_dir / "run.json")


def _load(record_dir: Path) -> UploadRecord:
    return UploadRecord.model_validate_json(
        (record_dir / "run.json").read_text(encoding="utf-8")
    )
