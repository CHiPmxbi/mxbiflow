"""CogMatrix, as an experiment's ``main`` uses it (#350).

Opening :class:`CogMatrix` creates the run's session there; :meth:`CogMatrix.finish`
ends it and uploads the files ``main`` lists. An experiment that does not open it
records nothing in CogMatrix.
"""

from collections.abc import Sequence
from pathlib import Path
from threading import Thread

from ..gameloop.game import Game
from ..infra.progress import Progress
from .active_run import active_run
from .archive.camera_recording import EXPORT_RECORDING, CameraVideo
from .archive.cogmatrix_sync import (
    END_SESSION,
    UPLOAD_RECORDING,
    UPLOAD_RESULTS,
    CogMatrixSync,
    files_by_asset,
)
from .config.cogmote_config import cogmatrix_target, subject_ids
from .dto.remote import CogMatrixConfig
from .finishing import FinishTask, finishing


class CogMatrix:
    """Records the run ``game`` is about to play in CogMatrix.

    This also completes the uploads of earlier runs in the background. A run that
    crashed or lost power uploads nothing: its session ends as aborted and its data
    stays on the rig, for a person to look at.

    Raises :class:`~mxbiflow.errors.RunRefused` when the run cannot be recorded, such
    as without a protocol. CogMatrix itself may be out of reach.
    """

    def __init__(
        self,
        game: Game,
        config: CogMatrixConfig,
        *,
        title: str,
    ) -> None:
        self._game = game
        self._session = game.session
        self._finished = False
        self._subject_ids = subject_ids(game.session.config)
        target = cogmatrix_target(config, self._subject_ids)
        self._sync = CogMatrixSync()
        self._sync.start(game.session, target=target, title=title)
        active_run().cogmatrix = self
        # Earlier runs' uploads, recordings among them, must not delay this one.
        Thread(
            target=self._sync.retry_pending, name="cogmatrix-retry", daemon=True
        ).start()

    @property
    def finished(self) -> bool:
        return self._finished

    def finish(self, files: Sequence[Path], video: CameraVideo | None = None) -> None:
        """End the session and upload ``files``, then ``video``.

        ``files`` are paths in the session's data directory, as
        :meth:`~mxbiflow.models.session.Session.animal_data_path` gives; a directory
        stands for every file in it, and one that does not exist is skipped. A file
        uploads under its path without the date and session number.

        What fails is completed in the background of a later run. Raises
        :class:`ValueError` for a path outside this run's directories.
        """
        uploads = files_by_asset(self._session, files)
        steps = (END_SESSION, UPLOAD_RESULTS)
        if video is not None:
            steps += (EXPORT_RECORDING, UPLOAD_RECORDING)

        def run(progress: Progress) -> None:
            self._sync.finish(
                self._session,
                files=uploads,
                camera_video=video,
                subject_configs=self._subject_configs(),
                progress=progress,
            )

        finishing(self._game).run(FinishTask(steps, run))
        self._finished = True

    def abort_task(self) -> FinishTask:
        """End the session as aborted and upload nothing, for :mod:`.failures`."""

        def run(progress: Progress) -> None:
            self._sync.abort(self._session, progress=progress)

        return FinishTask((END_SESSION,), run)

    def _subject_configs(self) -> dict[str, object]:
        return {
            self._subject_ids[subject.name]: subject.config.model_dump(mode="json")
            for subject in self._session.subjects()
        }
