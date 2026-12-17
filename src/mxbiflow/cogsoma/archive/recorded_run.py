"""A run's record on the rig, and its upload to CogMatrix from that record.

The record under ``.mxbiflow/state/cogmatrix/`` says what to upload and what CogMatrix
already has. The experiment's run writes it (:mod:`..cogmatrix`) and uploads from
memory. When that fails the record stays, for the command a person runs after finding
the cause (:mod:`.upload_command`). No run looks at the record of another.

The node writes as itself with the CogMatrix token cogmoteGO serves on loopback
(``cogmatrix.auth.CogmoteTokenAuth``). CogMatrix links the session to the device of the
token, which an administrator must have created. The node registers as an uploader of
the session when it creates it and uploads with ``sessions.upload_data`` (#216): the
files the experiment listed, then the camera recordings (#195), then nothing more, which
closes the list. CogMatrix skips what it already has, so a repeated upload sends only the
rest, and marks the session's data complete once every file arrived.
"""

import fcntl
import shutil
from collections.abc import Callable, Iterator, Mapping
from concurrent.futures import ThreadPoolExecutor, wait
from contextlib import contextmanager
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


def session_url(endpoint: str, session_id: UUID) -> str:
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
    """A run's record, the directory that keeps it, and what CogMatrix needs of it.

    Each function does one thing, skips it when the record says it is done and saves
    that it is. A request that fails for the network is tried :data:`ATTEMPTS` times.
    """

    directory: Path
    record: UploadRecord
    client_factory: ClientFactory = cogmote_client
    _lock: TextIOWrapper | None = field(default=None, repr=False)

    @classmethod
    def load(
        cls, directory: Path, *, client_factory: ClientFactory = cogmote_client
    ) -> Self:
        text = (directory / "run.json").read_text(encoding="utf-8")
        return cls(directory, UploadRecord.model_validate_json(text), client_factory)

    @property
    def name(self) -> str:
        """Its date and number, such as ``20261216-7``."""
        return self.directory.name

    @property
    def session_id(self) -> UUID:
        if self.record.session_id is None:
            raise RuntimeError(f"run {self.name} has no CogMatrix session")
        return UUID(self.record.session_id)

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

    def save_end(
        self,
        ended_at: datetime,
        status: ExperimentSessionStatus,
        *,
        files: Mapping[str, Path] | None = None,
        video: CameraVideo | None = None,
    ) -> None:
        """Write how the run ended and what to upload of it, ``files`` by asset name.

        From then on the record is enough to do the rest, also in another process.
        """
        self.record.ended_at = milliseconds(ended_at)
        self.record.status = status
        self.record.files = dict(files or {})
        self.record.camera_video = video
        self.save()

    def complete(self, progress: Progress) -> None:
        """Give CogMatrix everything it lacks of a run that was played to its end.

        Raises what stopped it, with the record saved up to there.
        """
        self.create_session()
        self.end_session(progress)
        self.upload_files(progress)
        self.upload_recording(progress)
        self.close()

    def create_session(self, *, attempts: int = ATTEMPTS) -> None:
        """Create the session, unless CogMatrix has it, and register as its uploader."""
        record = self.record
        with self._client() as client:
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
            if not record.registered:
                session_id = self.session_id
                _try(
                    lambda: client.sessions.upload_data(session_id, [], complete=False),
                    attempts,
                )
                record.registered = True
                self.save()

    def end_session(self, progress: Progress) -> None:
        """End the session as the run ended, unless it is already."""
        record = self.record
        if record.ended_at is None:
            raise RuntimeError(f"run {self.name} has not ended")
        progress.start(END_SESSION)
        if not record.ended:
            end = EndExperimentSessionInput(
                id=self.session_id,
                status=record.status,
                # CogMatrix needs the end strictly after the start; a run that died
                # before writing anything ends at its start.
                ended_at=max(
                    record.ended_at, record.started_at + timedelta(milliseconds=1)
                ),
            )
            with self._client() as client:
                _try(lambda: _end(client, end))
            record.ended = True
            self.save()
            logger.info(
                "CogMatrix session %s ended as %s", self.session_id, record.status.value
            )
        progress.done(END_SESSION, url=session_url(record.target.url, self.session_id))

    def upload_files(self, progress: Progress) -> None:
        """Upload the files the experiment listed."""
        files = self.record.files
        progress.start(UPLOAD_RESULTS, total=len(files))
        self._upload(files)
        progress.advance(UPLOAD_RESULTS, len(files))
        progress.done(UPLOAD_RESULTS)

    def upload_recording(self, progress: Progress) -> None:
        """Upload the exported camera recording, if there is one, and delete the
        segments it was exported from."""
        video = self.record.camera_video
        if video is None:
            return
        if not self.record.exported:
            raise ExportError("the camera recording is not exported")
        exports = sorted((self.directory / "camera").glob("*"))
        size = sum(f.stat().st_size for f in exports)
        sent: list[int] = []

        def count_sent(response: httpx.Response) -> None:
            if response.request.method == "PUT" and response.is_success:
                sent.append(int(response.request.headers.get("Content-Length", 0)))

        progress.start(UPLOAD_RECORDING, total=size, in_bytes=True)
        # The client sends the parts of a large file from several threads, but the
        # screen may only be drawn from this one: it passes on what they count.
        with ThreadPoolExecutor(max_workers=1) as pool:
            upload = pool.submit(
                self._upload,
                {f"camera-{f.name}": f for f in exports},
                on_response=count_sent,
            )
            while not upload.done():
                wait([upload], timeout=0.5)
                # A file sent again counts twice.
                progress.advance(UPLOAD_RECORDING, min(sum(sent), size))
            upload.result()
        for segment in video.segments:
            segment.unlink(missing_ok=True)
        progress.done(UPLOAD_RECORDING)

    def close(self) -> None:
        """Tell CogMatrix that every file is there, which starts the analysis."""
        self._upload({}, complete=True)
        logger.info("CogMatrix session %s complete", self.session_id)

    def _upload(
        self,
        files: Mapping[str, Path],
        *,
        complete: bool = False,
        on_response: Callable[[httpx.Response], None] = lambda _: None,
    ) -> None:
        with self._client(on_response) as client:
            _try(
                lambda: client.sessions.upload_data(
                    self.session_id,
                    files,
                    repository_id=self.record.target.repository_id,
                    complete=complete,
                )
            )

    @contextmanager
    def _client(
        self, on_response: Callable[[httpx.Response], None] = lambda _: None
    ) -> Iterator[CogMatrixClient]:
        """A client; ``on_response`` gets the answers of the storage."""
        with (
            httpx.Client(
                timeout=STORAGE_TIMEOUT, event_hooks={"response": [on_response]}
            ) as storage,
            self.client_factory(self.record.target.url, storage) as client,
        ):
            yield client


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
    attempts: int = ATTEMPTS,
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
