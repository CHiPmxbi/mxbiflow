"""Record the run in CogMatrix: a session at its start, its data at its end (#172).

Only an experiment whose ``main`` opens :class:`~mxbiflow.cogsoma.cogmatrix.CogMatrix`
is recorded (#290, #350), and only the files it lists after the run upload.

The session is created when the run starts. If CogMatrix cannot be reached then, the run
plays anyway and its session is created at the end. What fails at the end, after a few
attempts, is told to the device's subscribers: the record stays on the rig for
``mxbiflow upload`` (:mod:`.upload_command`), and the next run does not touch it.

An aborted run uploads nothing: whether its data is worth it is for a person to decide.
Its list stays open, because CogMatrix would otherwise take the data as complete and
start the analysis of a session without any.

A completed run also uploads where each subject's next run starts,
``subject-configs.json`` keyed by subject ID (#307), for the record; CogMatrix does not
interpret it.
"""

import json
from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Any

from cogmatrix import ExperimentSessionStatus
from cogmatrix.git import code_version

from ...core.path import get_base_path
from ...infra.progress import Progress
from ...models.session import Session
from ...utils.logger import logger
from ..config.cogmote_config import CogMatrixTarget, CogmoteConfigError
from ..report.notify import notify
from .camera_recording import CameraVideo
from .recorded_run import (
    ClientFactory,
    RecordedRun,
    UploadRecord,
    cogmote_client,
    get_cogmatrix_state_path,
    milliseconds,
)

SUBJECT_CONFIGS_ASSET = "subject-configs.json"
"""The asset of a completed run's subject configurations, by subject ID (#307)."""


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
        self._started: RecordedRun | None = None

    def start(
        self,
        session: Session,
        *,
        target: CogMatrixTarget,
        title: str,
    ) -> None:
        """Record the started run and create its CogMatrix session.

        Raises :class:`~mxbiflow.cogsoma.config.cogmote_config.CogmoteConfigError`
        when the experiment has no git version.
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
            started_at=milliseconds(session.start_at),
            title=title,
            notes=session.note or None,
            data_root=session.data_root,
            data_path=session.data_path,
        )
        name = str(session.data_path).replace("/", "-")
        run = RecordedRun(self._records_dir / name, record)
        run.lock()
        run.save()
        self._started = run
        try:
            # Once: the animals do not wait for it.
            run.upload(Progress(), client_factory=self._client_factory, attempts=1)
        except Exception as error:  # noqa: BLE001 - the end of the run creates it
            logger.warning("CogMatrix session not created yet: %s", error)

    def end(
        self,
        session: Session,
        *,
        files: Mapping[str, Path],
        camera_video: CameraVideo | None = None,
        subject_configs: dict[str, Any] | None = None,
    ) -> None:
        """Record that the run completed and what to upload, before any upload.

        ``files`` are by asset name. ``subject_configs``, where each subject's next
        run starts by subject ID, upload as ``subject-configs.json``.
        """
        run = self._run
        run.record.ended_at = milliseconds(session.end_at or datetime.now(UTC))
        run.record.files = dict(files)
        if subject_configs is not None:
            path = run.directory / SUBJECT_CONFIGS_ASSET
            path.write_text(
                json.dumps(subject_configs, ensure_ascii=False, indent=2),
                encoding="utf-8",
            )
            run.record.files[SUBJECT_CONFIGS_ASSET] = path
        run.record.camera_video = camera_video
        run.save()

    def abort(self, session: Session) -> None:
        """Record that the run did not complete: its session ends as aborted."""
        self._run.record.ended_at = milliseconds(session.end_at or datetime.now(UTC))
        self._run.record.status = ExperimentSessionStatus.aborted
        self._run.save()

    def export(self, progress: Progress) -> None:
        """Export the camera video, which needs no network.

        MediaMTX deletes its segments after a while, so this does not wait for a
        successful upload.
        """
        self._run.export(progress)

    def upload(self, progress: Progress) -> None:
        """End the session and upload the files, then the exported camera video.

        The video's segments are deleted once uploaded. When it fails, the device's
        subscribers are told what to do, and the error is raised.
        """
        run = self._run
        try:
            run.upload(progress, client_factory=self._client_factory)
        except Exception as error:
            run.record.error = str(error) or type(error).__name__
            run.save()
            _tell_not_uploaded(run, run.record.error)
            raise
        finally:
            run.release()

    @property
    def _run(self) -> RecordedRun:
        if self._started is None:
            raise RuntimeError("the run is not recorded in CogMatrix")
        return self._started


def _tell_not_uploaded(run: RecordedRun, reason: str) -> None:
    record = run.record
    try:
        notify(
            f"{record.title} is not complete in CogMatrix",
            f"{reason}\n\n"
            f"Its data stays on the device:\n"
            f"{record.data_root / record.data_path}\n"
            f"{record.data_root / '<animal>' / record.data_path}\n\n"
            f"Nothing uploads it by itself. Once the cause is fixed, run on the "
            f"device, in {get_base_path()}:\n"
            f"uv run mxbiflow upload {run.name}",
            severity="critical",
        )
    except Exception:  # noqa: BLE001 - the failed step still shows it
        logger.exception("cannot tell that the run was not uploaded")


def files_by_asset(session: Session, paths: Sequence[Path]) -> dict[str, Path]:
    """The existing files among ``paths``, in the data root, by asset name.

    A directory stands for every file in it. The session already fixes the date and
    number, so ``<animal>/<date>/<number>/<stage>/<file>`` is ``<animal>/<stage>/<file>``,
    with ``/`` on every system.
    """
    if session.data_root is None or session.data_path is None:
        raise RuntimeError("Session is not started")
    run = session.data_path.parts
    files: dict[str, Path] = {}
    missing: list[str] = []
    for path in paths:
        if path.parts[:2] != run and path.parts[1:3] != run:
            raise ValueError(
                f"cannot upload {path}: it is not in this run's data, "
                f"{session.data_path} or <animal>/{session.data_path}"
            )
        found = session.data_root / path
        if found.is_dir():
            members = sorted(p for p in found.rglob("*") if p.is_file())
        else:
            members = [found] if found.is_file() else []
        if not members:
            missing.append(str(path))
        for file in members:
            parts = file.relative_to(session.data_root).parts
            at = 0 if parts[:2] == run else 1
            files["/".join(parts[:at] + parts[at + 2 :])] = file
    if missing:
        logger.info("nothing to upload at %s", ", ".join(missing))
    return files
