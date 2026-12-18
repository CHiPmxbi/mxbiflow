"""The rig camera, as an experiment's ``main`` uses it, in a ``with`` statement."""

from datetime import timedelta
from pathlib import Path
from types import TracebackType
from typing import Self

from ...errors import RunRefused
from ...gameloop.game import Game
from ...infra.progress import Progress, Step
from ...models.trial import TrialMark
from ...utils.logger import logger
from ..dto.remote import CameraConfig
from ..finish_steps import FinishSteps
from .captions import Caption
from .export import export_video
from .mediamtx import CameraRecording, CameraStartError, CameraVideo

EXPORT_VIDEO = Step("export_recording", "Export the camera recording")


def export_with_progress(
    video: CameraVideo, directory: Path, progress: Progress
) -> None:
    """:func:`export_video` as the step :data:`EXPORT_VIDEO`."""
    total = sum(s.stat().st_size for s in video.segments if s.is_file())
    progress.start(EXPORT_VIDEO, total=total, in_bytes=True)
    for written in export_video(video, directory):
        progress.advance(EXPORT_VIDEO, written)
    progress.done(EXPORT_VIDEO)


def trial_caption(trial: TrialMark) -> Caption:
    """The line the recording shows for ``trial``."""
    result = {True: "correct", False: "incorrect", None: "-"}[trial.correct]
    return Caption(
        trial.at,
        f"trial {trial.trial_id} | {trial.animal} | "
        f"{trial.stage}@{trial.level} | {result}",
    )


class Camera:
    """Records the run ``game`` is about to play; without a ``config`` it does nothing.

    The export is one of ``steps`` after the run. When the ``with`` block ends while it
    still records, as after an error, the recording is stopped and exported into the
    run's data directory. Raises :class:`~mxbiflow.errors.RunRefused` when MediaMTX cannot
    record.
    """

    def __init__(
        self, game: Game, config: CameraConfig | None, *, steps: FinishSteps
    ) -> None:
        self._game = game
        self._config = config
        self._progress = steps.progress
        self._recording: CameraRecording | None = None
        if config is not None:
            recording = CameraRecording()
            try:
                recording.start()
            except CameraStartError as error:
                raise RunRefused(str(error)) from error
            self._recording = recording

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        if self._recording is None:
            return
        try:
            self.export(self.stop())
        except Exception:  # noqa: BLE001 - never mask the error that ended the block
            logger.exception("cannot keep the camera recording")

    def stop(self) -> CameraVideo | None:
        """Stop recording and return the video, ``None`` when there is none."""
        recording, self._recording = self._recording, None
        if recording is None or self._config is None:
            return None
        return recording.stop(
            [trial_caption(trial) for trial in self._game.mxbiflow.trials],
            capture_latency=timedelta(milliseconds=self._config.capture_latency_ms),
        )

    def export(self, video: CameraVideo | None) -> None:
        """Export ``video`` into ``camera/`` in the run's data directory.

        Use it when CogMatrix does not take the recording. A failed export leaves the
        recording to MediaMTX's retention.
        """
        if video is None:
            return
        progress = self._progress
        with progress.step(EXPORT_VIDEO):
            directory = self._game.session.absolute_data_path
            if directory is None:
                raise RuntimeError("the session was never started")
            export_with_progress(video, directory / "camera", progress)
