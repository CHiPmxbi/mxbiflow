"""A run's record on the rig, and its upload to CogMatrix from that record.

The record under ``.mxbiflow/state/cogmatrix/`` says what to upload and what CogMatrix
already has. The experiment's run writes it (:mod:`.cogmatrix_sync`) and uploads from
memory. When that fails the record stays, for the command a person runs after finding
the cause (:mod:`.upload_command`). No run looks at the record of another.

The node writes as itself with the CogMatrix token cogmoteGO serves on loopback
(``cogmatrix.auth.CogmoteTokenAuth``). CogMatrix links the session to the device of the
token, which an administrator must have created. The node registers as an uploader of
the session when it creates it and uploads with ``sessions.upload_data`` (#216): the
files the experiment listed, with the list kept open, then the camera recordings (#195),
closing it. CogMatrix skips what it already has, so a repeated upload sends only the
rest, and marks the session's data complete once every file arrived.
"""

import fcntl
import shutil
from collections.abc import Callable
from dataclasses import dataclass, field
from datetime import datetime, timedelta
from io import TextIOWrapper
from pathlib import Path
from typing import Any, Self
from urllib.parse import urljoin
from uuid import UUID

import httpx
import stamina
from cogmatrix import (
    CodeVersion,
    CogMatrixClient,
    EndExperimentSessionInput,
    ExperimentSessionStatus,
    GraphQLError,
    HTTPError,
    StorageError,
    TransportError,
)
from cogmatrix.auth import AuthenticationError, CogmoteTokenAuth
from cogmatrix.transfer import STORAGE_TIMEOUT, UploadInterrupted
from pydantic import BaseModel, ConfigDict, Field

from ...core.path import get_internal_state_path
from ...infra.progress import Progress, Step
from ...utils.logger import logger
from ..config.cogmote_config import CogMatrixTarget
from .camera_recording import CameraVideo, ExportError, export_with_progress

END_SESSION = Step("end_session", "End the CogMatrix session")
UPLOAD_RESULTS = Step("upload_results", "Upload the results")
UPLOAD_RECORDING = Step("upload_recording", "Upload the camera recording")

ATTEMPTS = 4
"""How often a request is tried: it waits 5, 15 and 45 seconds in between."""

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
    files: dict[str, Path] = Field(default_factory=dict)
    """The files to upload, by asset name, known once the run completed."""
    camera_video: CameraVideo | None = None
    error: str | None = None
    """Why the last upload failed."""
    exported: bool = False
    """The exports of ``camera_video`` are complete in the record's directory."""


def get_cogmatrix_state_path() -> Path:
    return get_internal_state_path() / "cogmatrix"


class RunInUse(Exception):
    """Another process plays or uploads the run."""


@dataclass
class RecordedRun:
    """A run's record and the directory that keeps it."""

    directory: Path
    record: UploadRecord
    _lock: TextIOWrapper | None = field(default=None, repr=False)

    @classmethod
    def load(cls, directory: Path) -> Self:
        text = (directory / "run.json").read_text(encoding="utf-8")
        return cls(directory, UploadRecord.model_validate_json(text))

    @property
    def name(self) -> str:
        """Its date and number, such as ``20261216-7``."""
        return self.directory.name

    def lock(self) -> None:
        """Keep other processes off the run until :meth:`release` or this one's end.

        Raises :class:`RunInUse` when another process holds it.
        """
        self.directory.mkdir(parents=True, exist_ok=True)
        lock = (self.directory / "lock").open("w")
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as error:
            lock.close()
            raise RunInUse(f"run {self.name} is still running") from error
        self._lock = lock

    def release(self) -> None:
        if self._lock is not None:
            self._lock.close()
            self._lock = None

    def save(self) -> None:
        self.directory.mkdir(parents=True, exist_ok=True)
        tmp = self.directory / "run.json.tmp"
        tmp.write_text(self.record.model_dump_json(indent=2), encoding="utf-8")
        tmp.replace(self.directory / "run.json")

    def forget(self) -> None:
        shutil.rmtree(self.directory)
        self.release()

    def export(self, progress: Progress) -> None:
        """Export the camera video to standard MP4 in the record's directory (#245).

        Raises with the segments untouched; another export starts over.
        """
        if self.record.camera_video is None or self.record.exported:
            return
        export_with_progress(
            self.record.camera_video, self.directory / "camera", progress
        )
        self.record.exported = True
        self.save()

    def upload(
        self,
        progress: Progress,
        *,
        client_factory: ClientFactory,
        attempts: int = ATTEMPTS,
    ) -> None:
        """Send what CogMatrix lacks, and forget the run once it has everything.

        A run that has not ended only gets its session. Raises what stopped it, with
        the record saved up to there; a request that failed for the network was tried
        ``attempts`` times.
        """
        record = self.record
        sent: int | None = None  # camera video bytes, counted once their upload starts
        video_size = 0

        def count_sent(response: httpx.Response) -> None:
            nonlocal sent
            if sent is None or response.request.method != "PUT":
                return
            if response.is_success:
                sent += int(response.request.headers.get("Content-Length", 0))
                # A file sent again counts twice.
                progress.advance(UPLOAD_RECORDING, min(sent, video_size))

        with (
            httpx.Client(
                timeout=STORAGE_TIMEOUT, event_hooks={"response": [count_sent]}
            ) as storage,
            client_factory(record.target.url, storage) as client,
        ):
            progress.start(END_SESSION)
            if record.session_id is None:
                created = _try(
                    lambda: client.sessions.create_from_device(
                        _device_config(record.target),
                        protocol_id=record.target.protocol_id,
                        code=record.code,
                        started_at=record.started_at,
                        title=record.title,
                        notes=record.notes,
                    ),
                    attempts,
                    on=not_sent,
                )
                record.session_id = str(created.id)
                self.save()
                logger.info("CogMatrix session %s created", record.session_id)
            session_id = UUID(record.session_id)
            if not record.registered:
                _try(
                    lambda: client.sessions.upload_data(session_id, [], complete=False),
                    attempts,
                )
                record.registered = True
                self.save()
            if record.ended_at is None:
                return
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
                _try(lambda: _end(client, end), attempts)
                record.ended = True
                self.save()
            progress.done(
                END_SESSION, url=session_url(record.target.url, record.session_id)
            )
            if record.status is ExperimentSessionStatus.aborted:
                # Its list stays open: closing it would start the analysis.
                self.forget()
                logger.info("CogMatrix session %s aborted", record.session_id)
                return
            progress.start(UPLOAD_RESULTS, total=len(record.files))
            repository_id = record.target.repository_id
            _try(
                lambda: client.sessions.upload_data(
                    session_id,
                    record.files,
                    repository_id=repository_id,
                    complete=False,
                ),
                attempts,
            )
            progress.advance(UPLOAD_RESULTS, len(record.files))
            progress.done(UPLOAD_RESULTS)
            recordings: dict[str, Path] = {}
            if record.camera_video is not None:
                if not record.exported:
                    raise ExportError("the camera recording is not exported")
                exports = sorted((self.directory / "camera").glob("*"))
                recordings = {f"camera-{f.name}": f for f in exports}
                video_size = sum(f.stat().st_size for f in exports)
                progress.start(UPLOAD_RECORDING, total=video_size, in_bytes=True)
                sent = 0
            # The last call closes the list, also without a recording.
            _try(
                lambda: client.sessions.upload_data(
                    session_id, recordings, repository_id=repository_id
                ),
                attempts,
            )
            if record.camera_video is not None:
                for segment in record.camera_video.segments:
                    segment.unlink(missing_ok=True)
                progress.done(UPLOAD_RECORDING)
        self.forget()
        logger.info("CogMatrix session %s complete", record.session_id)


def _end(client: CogMatrixClient, end: EndExperimentSessionInput) -> None:
    try:
        client.sessions.end(end)
    except GraphQLError as error:
        # Only a running session can be ended: an earlier request did, and its answer
        # was lost, or a person did.
        if not any(_code(e) == "CONFLICT" for e in error.errors):
            raise


def _code(error: dict[str, Any]) -> str | None:
    return (error.get("extensions") or {}).get("code")


def _try[T](
    request: Callable[[], T],
    attempts: int,
    *,
    on: Callable[[Exception], bool] | None = None,
) -> T:
    for attempt in stamina.retry_context(
        on=on or may_pass,
        attempts=attempts,
        timeout=None,
        wait_initial=5,
        wait_exp_base=3,
        wait_max=45,
        wait_jitter=0,
    ):
        with attempt:
            if attempt.num > 1:
                logger.info("trying CogMatrix again, %d of %d", attempt.num, attempts)
            return request()
    raise AssertionError("stamina raises the last error")


def may_pass(error: Exception) -> bool:
    """The same request may succeed a little later: the network or a server failed.

    A presigned storage URL that expired and a token cogmoteGO cannot fetch now count
    too. What CogMatrix refused, such as an unknown device or a file it has with other
    content, stays refused.
    """
    if isinstance(error, UploadInterrupted) and isinstance(error.__cause__, Exception):
        return may_pass(error.__cause__)
    if isinstance(error, HTTPError):
        return error.status_code >= 500
    return isinstance(
        error,
        (TransportError, StorageError, AuthenticationError, httpx.TransportError),
    )


def not_sent(error: Exception) -> bool:
    """CogMatrix never saw the request, so sending it again cannot do it twice.

    Creating a session needs this: one whose answer was lost exists already.
    """
    return isinstance(error, AuthenticationError) or isinstance(
        error.__cause__, (httpx.ConnectError, httpx.ConnectTimeout)
    )


def milliseconds(moment: datetime) -> datetime:
    # CogMatrix timestamps have millisecond precision.
    return moment.replace(microsecond=moment.microsecond // 1000 * 1000)


def _device_config(target: CogMatrixTarget) -> dict[str, Any]:
    """The part of cogmote's former device configuration the CogMatrix client reads."""
    return {
        "operator": target.operator.model_dump(),
        "experiment": {"subjects": [{"id": str(id)} for id in target.subject_ids]},
    }
