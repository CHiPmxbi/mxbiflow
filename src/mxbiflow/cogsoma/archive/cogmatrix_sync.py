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

A completed run on a protocol that tracks progress, as the cogmote
configuration says, records its subjects' progress (#285): the ``progress``
data asset, keyed by subject ID (the run keeps it by animal name, and the
cogmote configuration maps the names to IDs), and the
completed end go to CogMatrix in one GraphQL request, because CogMatrix refuses
a completed session without it (cagelab/cogmatrix ADR 0047). An aborted run
records none.

Progress that a completed run could not record blocks the next start
(:meth:`CogMatrixSync.record_pending_progress`): the start writes it and is
refused either way, because cogmote sent that start the progress from before
the run. The run's other uploads follow in the background of the next start.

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
from cogmatrix.graphql.input_types import CreateDataAssetInput
from cogmatrix.transfer import STORAGE_TIMEOUT
from pydantic import BaseModel, Field, JsonValue
from pymotego import Client

from ...core.path import get_base_path, get_internal_state_path
from ...models.session import SNAPSHOT_ASSET, Session
from ...utils.logger import logger
from ..config.cogmote_config import CogmoteConfigError, subject_ids, tracks_progress
from ..dto.cogmatrix import CogMatrixSession
from ..dto.cogmote import ExperimentSubject
from ..report.run_end import (
    COGMATRIX_STEPS,
    END_SESSION,
    EXPORT_RECORDING,
    UPLOAD_RECORDING,
    UPLOAD_RESULTS,
    RunEnd,
)
from .camera_recording import CameraVideo, export_recording

type ClientFactory = Callable[[str, httpx.Client], CogMatrixClient]
"""Builds a client for the endpoint that sends file bytes with the given storage client."""


def cogmote_client(endpoint: str, storage: httpx.Client) -> CogMatrixClient:
    return CogMatrixClient(
        endpoint, auth=CogmoteTokenAuth(endpoint), storage_client=storage
    )


PROGRESS_ROLE = "progress"

END_WITH_PROGRESS = """
mutation EndExperimentSessionWithProgress(
  $progress: CreateDataAssetInput!
  $end: EndExperimentSessionInput!
) {
  createDataAsset(input: $progress) { id }
  endExperimentSession(input: $end) { id }
}
"""


def session_url(endpoint: str, session_id: str) -> str:
    """The session in the CogMatrix web app, served next to its GraphQL endpoint."""
    return urljoin(endpoint, f"/sessions?session={session_id}")


class PendingRun(BaseModel):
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
    progress: dict[str, JsonValue] | None = None
    """The subjects' progress by subject ID, recorded with the completed end."""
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
        state_dir: Path | None = None,
        client_factory: ClientFactory = cogmote_client,
        read_config: Callable[[], dict[str, JsonValue]] = lambda: Client().get_config(),
    ) -> None:
        self._state_dir = state_dir or get_cogmatrix_state_path()
        self._client_factory = client_factory
        self._read_config = read_config
        self._current: Path | None = None

    @property
    def has_session(self) -> bool:
        """The current run is in CogMatrix, so :meth:`finish` has steps to report."""
        return self._current is not None

    def retry_pending(self) -> None:
        """Complete the runs that earlier starts left unfinished.

        Runs that never ended are ended as aborted first (#193).
        """
        if not self._state_dir.is_dir():
            return
        for run_dir in sorted(self._state_dir.iterdir()):
            if run_dir.is_dir() and run_dir != self._current:
                _end_abandoned(run_dir)
                self._sync(run_dir)

    def record_pending_progress(self) -> None:
        """Record progress that earlier completed runs left unrecorded.

        Raises :class:`~mxbiflow.cogsoma.config.cogmote_config.CogmoteConfigError`
        whenever there was any, so this start, configured with the progress from
        before those runs, does not run: the next start gets the recorded one.
        The records are kept until CogMatrix has the progress. An unreadable
        record may hold progress too, so it refuses the start as well, naming
        the record to repair or remove.
        """
        if not self._state_dir.is_dir():
            return
        run_dirs = [d for d in sorted(self._state_dir.iterdir()) if d.is_dir()]
        pending: list[Path] = []
        for run_dir in run_dirs:
            try:
                if _unrecorded_progress(run_dir):
                    pending.append(run_dir)
            except (OSError, ValueError) as error:
                raise CogmoteConfigError(
                    f"the CogMatrix record {run_dir / 'run.json'} cannot be read, "
                    f"so it may hold unrecorded progress: {error}; repair or "
                    "remove it to start"
                ) from error
        if not pending:
            return
        failed = [d.name for d in pending if not self._sync(d, until_ended=True)]
        if failed:
            raise CogmoteConfigError(
                "progress of earlier runs is not recorded in CogMatrix "
                f"({', '.join(failed)}); runs stay blocked until it is"
            )
        raise CogmoteConfigError(
            "the previous run's progress is now recorded in CogMatrix; start again"
        )

    def start(self, session: Session, cogmatrix_session: CogMatrixSession) -> None:
        """Record the started run and create its CogMatrix session.

        ``cogmatrix_session`` is the experiment's declaration. Raises
        :class:`~mxbiflow.cogsoma.config.cogmote_config.CogmoteConfigError` when an
        animal of the run is not a subject of the cogmote experiment, so its
        progress could not be recorded.
        """
        try:
            config = self._read_config()
        except Exception as error:  # noqa: BLE001 - the run goes on without CogMatrix
            logger.warning("not recorded in CogMatrix: no cogmote config (%s)", error)
            return
        experiment = config.get("experiment")
        cogmatrix = config.get("cogmatrix")
        if not isinstance(experiment, dict) or not isinstance(cogmatrix, dict):
            logger.warning("not recorded in CogMatrix: no cogmote experiment config")
            return
        try:
            code = code_version(get_base_path())
        except Exception as error:  # noqa: BLE001 - CogMatrix needs the code version
            logger.warning("not recorded in CogMatrix: no git version (%s)", error)
            return
        if session.start_at is None or session.data_path is None:
            raise RuntimeError("Session is not started")
        ids = subject_ids(_subjects(config))
        strangers = sorted(set(session.animals) - set(ids))
        if strangers:
            raise CogmoteConfigError(
                f"{', '.join(strangers)} not among the subjects of the cogmote "
                f"experiment: {', '.join(ids)}"
            )

        run = PendingRun(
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
        run_dir = self._state_dir / str(session.data_path).replace("/", "-")
        _save(run_dir, run)
        self._current = run_dir
        session.on_upload(self._keep_named_file)
        self._sync(run_dir)

    def _keep_named_file(self, name: str, path: Path) -> None:
        if self._current is None:
            logger.warning("%s named after the run ended; not uploaded", path)
            return
        run = _load(self._current)
        run.named_files[name] = str(path)
        _save(self._current, run)

    def finish(
        self,
        session: Session,
        *,
        aborted: bool = False,
        camera_video: CameraVideo | None = None,
        steps: RunEnd | None = None,
    ) -> None:
        """End the run's CogMatrix session and upload its results and camera video.

        The camera video's segments are deleted once uploaded. ``steps`` receives the
        progress.
        """
        run_dir = self._current
        if run_dir is None:
            return
        run = _load(run_dir)
        snapshot = run_dir / "session.json"
        snapshot.write_text(
            json.dumps(session.snapshot(), ensure_ascii=False, indent=2),
            encoding="utf-8",
        )
        run.ended_at = _milliseconds(session.end_at or datetime.now(UTC))
        run.status = (
            ExperimentSessionStatus.aborted
            if aborted
            else ExperimentSessionStatus.completed
        )
        run.files = [str(snapshot)]
        subjects = _subjects(run.config)
        if not aborted and tracks_progress(subjects):
            ids = subject_ids(subjects)
            run.progress = {
                ids[name]: progress
                for name, progress in session.animals_progress().items()
            }
        run.camera_video = camera_video
        _save(run_dir, run)
        self._sync(run_dir, steps)
        self._current = None

    def _sync(
        self, run_dir: Path, steps: RunEnd | None = None, *, until_ended: bool = False
    ) -> bool:
        """Push what CogMatrix lacks; True when the run is complete and forgotten.

        ``until_ended`` stops once the session is ended, True then, and keeps
        the record for the uploads.
        """
        try:
            run = _load(run_dir)
        except (OSError, ValueError) as error:
            logger.warning("unreadable CogMatrix record %s: %s", run_dir, error)
            return False
        sent: int | None = None  # camera video bytes, counted once their upload starts

        def count_sent(response: httpx.Response) -> None:
            nonlocal sent
            if sent is None or response.request.method != "PUT":
                return
            if response.is_success and steps is not None:
                sent += int(response.request.headers.get("Content-Length", 0))
                steps.progress(UPLOAD_RECORDING, sent)

        try:
            with (
                httpx.Client(
                    timeout=STORAGE_TIMEOUT, event_hooks={"response": [count_sent]}
                ) as storage,
                self._client_factory(run.endpoint, storage) as client,
            ):
                if steps is not None:
                    steps.start(END_SESSION)
                if run.session_id is None:
                    created = client.sessions.create_from_device(
                        run.config,
                        protocol_id=_protocol_id(run.config),
                        code=run.code,
                        started_at=run.started_at,
                        title=run.title,
                        notes=run.notes,
                    )
                    run.session_id = str(created.id)
                    _save(run_dir, run)
                    logger.info("CogMatrix session %s created", run.session_id)
                session_id = UUID(run.session_id)
                if not run.registered:
                    client.sessions.upload_data(session_id, [], complete=False)
                    run.registered = True
                    _save(run_dir, run)
                if run.ended_at is None:
                    return False
                if not run.ended:
                    end = EndExperimentSessionInput(
                        id=session_id,
                        status=run.status,
                        # CogMatrix needs the end strictly after the start; a run
                        # that died before writing anything ends at its start.
                        ended_at=max(
                            run.ended_at, run.started_at + timedelta(milliseconds=1)
                        ),
                    )
                    if run.progress is None:
                        client.sessions.end(end)
                    else:
                        _end_with_progress(client, end, run.progress)
                    run.ended = True
                    _save(run_dir, run)
                if until_ended:
                    return True
                if steps is not None:
                    steps.done(
                        END_SESSION, url=session_url(run.endpoint, run.session_id)
                    )
                files = _result_files(run)
                if steps is not None:
                    steps.start(UPLOAD_RESULTS, done=0, total=len(files))
                repository_id = _repository_id(run.config)
                client.sessions.upload_data(
                    session_id,
                    files,
                    repository_id=repository_id,
                    complete=False,
                )
                if steps is not None:
                    steps.progress(UPLOAD_RESULTS, len(files))
                    steps.done(UPLOAD_RESULTS)
                exports = run_dir / "camera"
                if run.camera_video is not None and not run.exported:
                    _export(run.camera_video, exports, steps)
                    run.exported = True
                    _save(run_dir, run)
                if steps is not None:
                    steps.done(EXPORT_RECORDING)
                recordings = sorted(exports.iterdir()) if exports.is_dir() else []
                if steps is not None:
                    total = sum(f.stat().st_size for f in recordings)
                    steps.start(UPLOAD_RECORDING, done=0, total=total, unit=True)
                    sent = 0
                client.sessions.upload_data(
                    session_id,
                    {f"camera-{f.name}": f for f in recordings},
                    repository_id=repository_id,
                )
                if run.camera_video is not None:
                    for segment in run.camera_video.segments:
                        segment.unlink(missing_ok=True)
                if steps is not None:
                    steps.done(UPLOAD_RECORDING)
        except Exception as error:  # noqa: BLE001 - kept for the next start
            if isinstance(error, UnregisteredDeviceError):
                logger.error(
                    "CogMatrix sync of %s deferred: an administrator must create "
                    "this rig's device in CogMatrix: %s",
                    run_dir.name,
                    error,
                )
            else:
                logger.warning("CogMatrix sync of %s deferred: %s", run_dir.name, error)
            if steps is not None:
                steps.fail(COGMATRIX_STEPS, _reason(error), retry=True)
            return False
        shutil.rmtree(run_dir)
        logger.info("CogMatrix session %s complete", run.session_id)
        return True


def _unrecorded_progress(run_dir: Path) -> bool:
    """Raises :class:`OSError` or :class:`ValueError` for an unreadable record."""
    run = _load(run_dir)
    return run.progress is not None and not run.ended


def _end_with_progress(
    client: CogMatrixClient,
    end: EndExperimentSessionInput,
    progress: dict[str, JsonValue],
) -> None:
    """End the session and create its progress asset in one request (one transaction)."""
    asset = CreateDataAssetInput(
        event_id=end.id,
        name=PROGRESS_ROLE,
        role=PROGRESS_ROLE,
        media_type="application/json",
        content=progress,
    )
    client.execute(
        END_WITH_PROGRESS,
        {
            "progress": asset.model_dump(mode="json", by_alias=True, exclude_none=True),
            "end": end.model_dump(mode="json", by_alias=True, exclude_none=True),
        },
    )


def _export(camera_video: CameraVideo, exports: Path, steps: RunEnd | None) -> None:
    if steps is None:
        export_recording(camera_video, exports)
        return
    total = sum(s.stat().st_size for s in camera_video.segments if s.is_file())
    steps.start(EXPORT_RECORDING, done=0, total=total, unit=True)
    written = 0

    def count_written(size: int) -> None:
        nonlocal written
        written += size
        steps.progress(EXPORT_RECORDING, written)

    export_recording(camera_video, exports, on_bytes=count_written)


def _end_abandoned(run_dir: Path) -> None:
    """End a run that no process ended as aborted, with the files it named."""
    try:
        run = _load(run_dir)
    except (OSError, ValueError) as error:
        logger.warning("unreadable CogMatrix record %s: %s", run_dir, error)
        return
    if run.ended_at is not None:
        return
    results: list[Path] = []
    if run.data_root is not None and run.data_path is not None:
        # <data root>/<animal>/<data path>/<stage>/result.jsonl
        results = sorted(Path(run.data_root).glob(f"*/{run.data_path}/*/result.jsonl"))
    named = [p for p in map(Path, run.named_files.values()) if p.is_file()]
    last = max((p.stat().st_mtime for p in [*results, *named]), default=None)
    ended = datetime.fromtimestamp(last, UTC) if last else run.started_at
    run.ended_at = _milliseconds(max(ended, run.started_at))
    run.status = ExperimentSessionStatus.aborted
    _save(run_dir, run)
    logger.info("run %s never ended; ending it as aborted", run_dir.name)


def _result_files(run: PendingRun) -> dict[str, Path]:
    """The files that upload with the results, by asset name; gone ones are skipped."""
    files = {name: Path(file) for name, file in run.named_files.items()}
    for snapshot in run.files:
        files[SNAPSHOT_ASSET] = Path(snapshot)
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


def _save(run_dir: Path, run: PendingRun) -> None:
    run_dir.mkdir(parents=True, exist_ok=True)
    tmp = run_dir / "run.json.tmp"
    tmp.write_text(run.model_dump_json(indent=2), encoding="utf-8")
    tmp.replace(run_dir / "run.json")


def _load(run_dir: Path) -> PendingRun:
    return PendingRun.model_validate_json(
        (run_dir / "run.json").read_text(encoding="utf-8")
    )
