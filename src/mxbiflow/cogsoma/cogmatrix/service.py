"""CogMatrix, as an experiment's ``main`` uses it (#172, #350).

Opening :class:`CogMatrix` creates the run's session there; :meth:`CogMatrix.finish`
ends it and uploads the files ``main`` lists. An experiment that does not open it
records nothing in CogMatrix.

This module gathers what CogMatrix needs from the run; cogmatrix-python keeps it in a
record on the rig and does the requests (:mod:`cogmatrix.recorded_session`). If
CogMatrix cannot be reached at the start, the run plays anyway and its session is
created at the end. What fails at the end, after a few attempts, is told to the device's
subscribers: the record stays for ``python -m mxbiflow.cogsoma upload`` (:mod:`.upload_command`),
and the next run does not touch it.

An aborted run uploads nothing: whether its data is worth it is for a person to decide.
Its list stays open, because CogMatrix would otherwise take the data as complete and
start the analysis of a session without any.
"""

import json
import logging
from collections.abc import Iterator, Sequence
from contextlib import contextmanager
from datetime import UTC, datetime
from pathlib import Path

from cogmatrix import DeclaredOperatorInput, ExperimentSessionStatus
from cogmatrix.git import code_version
from cogmatrix.recorded_session import RecordedSession, SessionRecord

from ...core.path import get_base_path
from ...models.session import Session
from ...utils.logger import logger
from ..active_run import active_run
from ..camera.mediamtx import CameraVideo
from ..camera.service import EXPORT_RECORDING
from ..dto.remote import CogMatrixConfig
from ..errors import CogmoteConfigError
from ..finishing import finishing
from ..notify import notify
from ..subject_ids import subject_ids
from .assets import files_by_asset
from .local_data import LocalData, get_cogmatrix_state_path
from .steps import (
    END_SESSION,
    UPLOAD_RECORDING,
    UPLOAD_RESULTS,
    complete,
    complete_aborted,
    export_camera_video,
)
from .target import CogMatrixTarget, cogmatrix_target

SUBJECT_CONFIGS_ASSET = "subject-configs.json"
"""Where each subject's next run starts, by subject ID (#307), for the record."""


class CogMatrix:
    """Records the run of ``session`` in CogMatrix.

    It does not look at earlier runs. A run that crashed uploads nothing: its session
    ends as aborted and its data stays on the rig, for a person to look at.

    Raises :class:`~mxbiflow.errors.RunRefused` when the run cannot be recorded, such
    as without a protocol or a git version. CogMatrix itself may be out of reach.
    """

    def __init__(
        self,
        session: Session,
        config: CogMatrixConfig,
        *,
        title: str,
    ) -> None:
        self._session = session
        self._finished = False
        self._subject_ids = subject_ids(session.config)
        target = cogmatrix_target(config, self._subject_ids)
        self._recorded, self._local = _record_session(
            session, target=target, title=title
        )
        active_run().cogmatrix = self
        # The requests are logged by cogmatrix-python: into the same log, as far as ours.
        logging.getLogger("cogmatrix").setLevel(logger.getEffectiveLevel())
        try:
            # Once: the animals do not wait for it.
            self._recorded.create_session(attempts=1)
        except Exception as error:  # noqa: BLE001 - the end of the run creates it
            logger.warning("CogMatrix session not created yet: %s", error)

    @property
    def finished(self) -> bool:
        return self._finished

    def finish(self, files: Sequence[Path], video: CameraVideo | None = None) -> None:
        """End the session and upload ``files``, then ``video``.

        ``files`` are paths in the session's data directory, as
        :meth:`~mxbiflow.models.session.Session.animal_data_path` gives; a directory
        stands for every file in it, and one that does not exist is skipped. A file
        uploads under its path without the date and session number.

        A request that fails for the network is tried again a few times. What fails
        then stays on the rig, and the device's subscribers are told to run
        ``python -m mxbiflow.cogsoma upload``. Raises :class:`ValueError` for a path outside this run's
        directories.
        """
        # On the rig first, so that the command can do whatever fails below.
        assets = files_by_asset(self._session, files)
        assets[SUBJECT_CONFIGS_ASSET] = self._write_subject_configs()
        # The video before the end: a session that ended has all it needs.
        self._local.camera_video = video
        self._local.save(self._recorded.directory)
        self._recorded.save_end(
            self._session.end_at or datetime.now(UTC),
            ExperimentSessionStatus.completed,
            assets,
        )

        progress = finishing().progress
        uploads = [END_SESSION, UPLOAD_RESULTS]
        if video is not None:
            # The export needs no network, and MediaMTX deletes the segments after a
            # while, so it does not wait for a successful upload.
            with progress.step(EXPORT_RECORDING):
                export_camera_video(self._recorded, self._local, progress)
            uploads.append(UPLOAD_RECORDING)
        with progress.step(*uploads), self._kept_if_it_fails():
            complete(self._recorded, self._local, progress)
        self._finished = True

    def abort(self) -> None:
        """End the session as aborted and upload nothing, for :mod:`..failures`."""
        progress = finishing().progress
        with progress.step(END_SESSION), self._kept_if_it_fails():
            self._recorded.save_end(
                self._session.end_at or datetime.now(UTC),
                ExperimentSessionStatus.aborted,
            )
            complete_aborted(self._recorded, progress)

    @contextmanager
    def _kept_if_it_fails(self) -> Iterator[None]:
        """Write down why the block failed and tell the device's subscribers; either way
        the session is free for ``python -m mxbiflow.cogsoma upload``."""
        try:
            yield
        except Exception as error:
            self._recorded.save_error(error)
            _tell_not_uploaded(self._recorded, self._local)
            raise
        finally:
            self._recorded.release()

    def _write_subject_configs(self) -> Path:
        configs = {
            self._subject_ids[subject.name]: subject.config.model_dump(mode="json")
            for subject in self._session.subjects()
        }
        path = self._recorded.directory / SUBJECT_CONFIGS_ASSET
        path.write_text(
            json.dumps(configs, ensure_ascii=False, indent=2), encoding="utf-8"
        )
        return path


def _record_session(
    session: Session, *, target: CogMatrixTarget, title: str
) -> tuple[RecordedSession, LocalData]:
    """Write the started session's record, which no other process can then upload."""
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
    record = SessionRecord(
        endpoint=target.url,
        subject_ids=target.subject_ids,
        operator=DeclaredOperatorInput(
            issuer=target.operator.issuer, subject=target.operator.subject
        ),
        protocol_id=target.protocol_id,
        repository_id=target.repository_id,
        code=code,
        started_at=session.start_at,
        title=title,
        notes=session.note or None,
    )
    name = str(session.data_path).replace("/", "-")
    recorded = RecordedSession(get_cogmatrix_state_path() / name, record)
    local = LocalData(data_root=session.data_root, data_path=session.data_path)
    recorded.lock()
    local.save(recorded.directory)
    recorded.save()
    return recorded, local


def _tell_not_uploaded(recorded: RecordedSession, local: LocalData) -> None:
    record = recorded.record
    try:
        notify(
            f"{record.title} is not complete in CogMatrix",
            f"{record.error}\n\n"
            f"Its data stays on the device:\n"
            f"{local.places()}\n\n"
            f"Nothing uploads it by itself. Once the cause is fixed, run on the "
            f"device, in {get_base_path()}:\n"
            f"uv run python -m mxbiflow.cogsoma upload {recorded.directory.name}",
            severity="critical",
        )
    except Exception:  # noqa: BLE001 - the failed step still shows it
        logger.exception("cannot tell that the session was not uploaded")
