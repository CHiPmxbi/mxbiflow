"""CogMatrix, as an experiment's ``main`` uses it.

``main`` opens ``CogMatrix`` in a ``with`` statement. Opening it creates the run's
session there; ``CogMatrix.finish`` ends it and uploads the files ``main`` lists. Registration must succeed before readiness.

``cogmatrix.pending_session`` does the requests and keeps the session's record on
the rig. What still fails after a few attempts is told to the device's subscribers, and
the record stays for ``python -m mxbiflow.cogsoma upload`` (``.upload_command``).

When the ``with`` block ends with an error the session ends as aborted: nothing is
uploaded, and its list of files stays open.
"""

import json
import logging
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path
from types import TracebackType
from typing import Self
from urllib.parse import urlsplit

from cogmatrix import CodeVersion, ExperimentSessionStatus
from cogmatrix.errors import CogMatrixError, DeviceAPIError
from cogmatrix.git import code_version
from cogmatrix.pending_session import PendingSession, SessionRecord

from ...core.path import get_base_path
from ...infra.progress import Progress
from ...models.session import Session
from ...models.session_config import CogMatrixConfig
from ...utils.logger import logger
from ..camera.mediamtx import CameraVideo
from ..camera.service import EXPORT_VIDEO
from ..errors import CogmoteConfigError
from ..notify import notify
from ..subject_ids import subject_ids
from .assets import files_by_asset
from .session_data import SessionData, get_cogmatrix_state_path
from .steps import (
    END_SESSION,
    UPLOAD_RESULTS,
    UPLOAD_VIDEO,
    complete,
    complete_aborted,
    export_camera_video,
)
from .target import CogMatrixTarget, cogmatrix_target

SUBJECT_CONFIGS_ASSET = "subject-configs.json"
"""Where each subject's next run starts, by subject ID, for the record."""


class CogMatrix:
    """Records the run of ``session`` in CogMatrix; its steps after the run go into
    ``progress``.

    A run that crashed uploads nothing: its session ends as aborted and its data stays
    on the rig.

    Raises ``RunRefused`` when the run cannot be recorded, such as
    without a repository. CogMatrix itself may be out of reach.
    """

    def __init__(
        self,
        session: Session,
        config: CogMatrixConfig | None,
        progress: Progress,
        *,
        title: str,
    ) -> None:
        self._session = session
        self._progress = progress
        self._finished = False
        self._subject_ids = subject_ids(session.config)
        target = cogmatrix_target(config, self._subject_ids)
        try:
            self._cogmatrix_session, self._session_data = _create_pending_session(
                session, target=target, title=title
            )
        except (ValueError, OSError, RuntimeError, CogMatrixError) as error:
            raise CogmoteConfigError(f"cannot prepare recording: {error}") from error
        # The requests are logged by cogmatrix-python: into the same log, as far as ours.
        logging.getLogger("cogmatrix").setLevel(logger.getEffectiveLevel())
        try:
            # Once: the animals do not wait for it.
            self._cogmatrix_session.create_session(attempts=1)
        except Exception as error:
            # Only a definitive rejection of the first PUT rules out creation.
            # A rejection of uploader registration follows a successful PUT.
            pending = self._cogmatrix_session
            if (
                isinstance(error, DeviceAPIError)
                and error.status_code in {400, 401, 403, 404, 422}
                and not pending.record.created
            ):
                try:
                    pending.forget()
                finally:
                    pending.release()
                raise CogmoteConfigError(
                    f"CogMatrix refused registration: {error}"
                ) from error
            # A lost response can hide a successful create. Reconcile the same
            # session as aborted, never as a completed run.
            self._abort()
            raise CogmoteConfigError(
                f"CogMatrix registration unconfirmed: {error}"
            ) from error

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        """End the session as aborted when the block ends with an error or without
        ``finish``; the latter raises."""
        if self._finished:
            return
        self._abort()
        if error is None:
            raise RuntimeError(
                "main opened CogMatrix but did not call cogmatrix.finish() after the "
                "run: nothing was uploaded"
            )

    def finish(self, files: Sequence[Path], video: CameraVideo | None = None) -> None:
        """End the session and upload ``files``, then ``video``.

        ``files`` are paths in the session's data directory, as
        ``animal_data_path`` gives; a directory
        stands for every file in it, and one that does not exist is skipped. A file
        uploads under its path without the date and session number.

        A request that fails for the network is tried again a few times. What fails
        then stays on the rig, and the device's subscribers are told to run
        ``python -m mxbiflow.cogsoma upload``. Raises ``ValueError`` for a path outside this run's
        directories.
        """
        # On the rig first, so that the command can do whatever fails below.
        if self._session.end_at is None:
            raise RuntimeError("session has no actual end time")
        assets = files_by_asset(self._session, files)
        assets[SUBJECT_CONFIGS_ASSET] = self._write_subject_configs()
        # The video before the end: a session that ended has all it needs.
        self._session_data.camera_video = video
        self._session_data.save(self._cogmatrix_session.directory)
        self._cogmatrix_session.save_end(
            self._session.end_at,
            ExperimentSessionStatus.completed,
            assets,
        )

        progress = self._progress
        uploads = [END_SESSION, UPLOAD_RESULTS]
        if video is not None:
            # The export needs no network, and MediaMTX deletes the segments after a
            # while, so it does not wait for a successful upload.
            with progress.step(EXPORT_VIDEO):
                export_camera_video(
                    self._cogmatrix_session, self._session_data, progress
                )
            uploads.append(UPLOAD_VIDEO)
        with progress.step(*uploads), self._kept_if_it_fails():
            complete(self._cogmatrix_session, self._session_data, progress)
        self._finished = True

    def _abort(self) -> None:
        """End the session as aborted and upload nothing."""
        progress = self._progress
        with progress.step(END_SESSION), self._kept_if_it_fails():
            self._cogmatrix_session.save_end(
                self._session.end_at or datetime.now(UTC),
                ExperimentSessionStatus.aborted,
            )
            complete_aborted(self._cogmatrix_session, progress)

    @contextmanager
    def _kept_if_it_fails(self) -> Iterator[None]:
        """Write down why the block failed and tell the device's subscribers; either way
        the session is free for ``python -m mxbiflow.cogsoma upload``."""
        try:
            yield
        except Exception as error:
            self._cogmatrix_session.save_error(error)
            _tell_not_uploaded(self._cogmatrix_session, self._session_data)
            raise
        finally:
            self._cogmatrix_session.release()

    def _write_subject_configs(self) -> Path:
        configs = {
            str(self._subject_ids[subject.name]): subject.config.model_dump(mode="json")
            for subject in self._session.subjects()
        }
        path = self._cogmatrix_session.directory / SUBJECT_CONFIGS_ASSET
        path.write_text(
            json.dumps(configs, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return path


def _experiment_code(root: Path) -> CodeVersion | None:
    """Do not borrow a parent checkout or store credentials in the upload record."""
    try:
        if not (root / ".git").exists():
            return None
        version = code_version(root)
        if version is None:
            return None
        address = version.repository
        if "://" not in address:
            # SSH shorthand, e.g. git@host:team/task.git.
            host, separator, path = address.partition(":")
            if not separator or "/" in host:
                return None
            address = f"ssh://{host}/{path}"
        url = urlsplit(address)
        if not url.hostname or url.scheme not in {"ssh", "git", "https", "http"}:
            return None
        clean = url._replace(
            netloc=url.netloc.rsplit("@", 1)[-1], query="", fragment=""
        ).geturl()
        return CodeVersion(
            repository=clean, revision=version.revision, dirty=version.dirty
        )
    except OSError, RuntimeError, ValueError:
        logger.warning("Git metadata unavailable, recording without code")
        return None


def _create_pending_session(
    session: Session, *, target: CogMatrixTarget, title: str
) -> tuple[PendingSession, SessionData]:
    """Write the started session's record, which no other process can then upload."""
    code = _experiment_code(get_base_path())
    if session.start_at is None:
        raise RuntimeError("Session is not started")
    record = SessionRecord(
        endpoint=target.url,
        subject_ids=target.subject_ids,
        repository_id=target.repository_id,
        code=code,
        started_at=session.start_at,
        title=title,
        notes=session.config.note or None,
    )
    name = str(session.data_path).replace("/", "-")
    cogmatrix_session = PendingSession(get_cogmatrix_state_path() / name, record)
    session_data = SessionData(data_root=session.data_root, data_path=session.data_path)
    # Never overwrite or later forget a pending record from an earlier run.
    cogmatrix_session.directory.mkdir(parents=True, exist_ok=False)
    cogmatrix_session.lock()
    try:
        session_data.save(cogmatrix_session.directory)
        cogmatrix_session.save()
    except BaseException:
        cogmatrix_session.release()
        raise
    return cogmatrix_session, session_data


def _tell_not_uploaded(
    cogmatrix_session: PendingSession, session_data: SessionData
) -> None:
    record = cogmatrix_session.record
    try:
        notify(
            f"{record.title} is not complete in CogMatrix",
            f"{record.error}\n\n"
            f"Its data stays on the device:\n"
            f"{session_data.places()}\n\n"
            f"Nothing uploads it by itself. Once the cause is fixed, run on the "
            f"device, in {get_base_path()}:\n"
            f"uv run python -m mxbiflow.cogsoma upload {cogmatrix_session.directory.name}",
            severity="critical",
        )
    except Exception:  # noqa: BLE001 - the failed step still shows it
        logger.exception("cannot tell that the session was not uploaded")
