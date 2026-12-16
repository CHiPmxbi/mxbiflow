"""CogMatrix, as an experiment's ``main`` uses it (#350).

Opening :class:`CogMatrix` creates the run's session there and names the data to
upload; :meth:`CogMatrix.upload` ends the session and uploads it. An experiment
that does not open it records nothing in CogMatrix.
"""

from collections.abc import Sequence
from threading import Thread

from ..gameloop.game import Game
from ..infra.data_logger import DataFile
from .active_run import active_run
from .archive.camera_recording import CameraVideo
from .archive.cogmatrix_sync import CogMatrixSync
from .config.cogmote_config import cogmatrix_target, subject_ids
from .dto.remote import CogMatrixConfig
from .report.run_end import FinishStep, RunEnd, RunEndStep


class CogMatrix:
    """Records the run ``game`` is about to play in CogMatrix.

    ``uploads`` are the data files to upload, each from every animal and stage
    that wrote it. They are kept from the start, so a run that loses power uploads
    them at the next start, when this also completes earlier runs in the background.

    Raises :class:`~mxbiflow.errors.RunRefused` when the run cannot be recorded, such
    as without a protocol. CogMatrix itself may be out of reach.
    """

    def __init__(
        self,
        game: Game,
        config: CogMatrixConfig,
        *,
        title: str,
        uploads: Sequence[DataFile],
    ) -> None:
        self._session = game.session
        self._subject_ids = subject_ids(game.session.config)
        target = cogmatrix_target(config, self._subject_ids)
        self._sync = CogMatrixSync()
        self._sync.start(game.session, target=target, title=title, uploads=uploads)
        active_run().cogmatrix = self
        # Earlier runs' uploads, recordings among them, must not delay this one.
        Thread(
            target=self._sync.retry_pending, name="cogmatrix-retry", daemon=True
        ).start()

    def upload(
        self, video: CameraVideo | None = None, *, aborted: bool = False
    ) -> FinishStep:
        """End the session and upload the data files, then ``video``.

        What fails is completed in the background of a later run.
        """
        names = (RunEndStep.END_SESSION, RunEndStep.UPLOAD_RESULTS)
        if video is not None:
            names += (RunEndStep.EXPORT_RECORDING, RunEndStep.UPLOAD_RECORDING)

        def run(run_end: RunEnd) -> None:
            self._sync.finish(
                self._session,
                aborted=aborted,
                camera_video=video,
                subject_configs=None if aborted else self._subject_configs(),
                steps=run_end,
            )

        return FinishStep(names, run)

    def _subject_configs(self) -> dict[str, object]:
        return {
            self._subject_ids[subject.name]: subject.config.model_dump(mode="json")
            for subject in self._session.subjects()
        }
