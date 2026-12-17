"""The rig camera, as an experiment's ``main`` uses it."""

from datetime import timedelta
from pathlib import Path

from ...errors import RunRefused
from ...gameloop.game import Game
from ...infra.progress import Progress, Step
from ...models.trial import TrialMark
from ..active_run import active_run
from ..dto.remote import CameraConfig
from ..finishing import finishing
from .captions import Caption
from .export import export_recording
from .mediamtx import CameraRecording, CameraStartError, CameraVideo

EXPORT_RECORDING = Step("export_recording", "Export the camera recording")


def export_with_progress(
    recorded: CameraVideo, directory: Path, progress: Progress
) -> None:
    """:func:`export_recording` as the step :data:`EXPORT_RECORDING`."""
    total = sum(s.stat().st_size for s in recorded.segments if s.is_file())
    progress.start(EXPORT_RECORDING, total=total, in_bytes=True)
    written = 0

    def count_written(size: int) -> None:
        nonlocal written
        written += size
        progress.advance(EXPORT_RECORDING, written)

    export_recording(recorded, directory, on_bytes=count_written)
    progress.done(EXPORT_RECORDING)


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

    Raises :class:`~mxbiflow.errors.RunRefused` when MediaMTX cannot record.
    """

    def __init__(self, game: Game, config: CameraConfig | None) -> None:
        self._game = game
        self._config = config
        self._recording: CameraRecording | None = None
        if config is not None:
            recording = CameraRecording()
            try:
                recording.start()
            except CameraStartError as error:
                raise RunRefused(str(error)) from error
            self._recording = recording
        active_run().camera = self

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
        progress = finishing().progress
        with progress.step(EXPORT_RECORDING):
            directory = self._game.session.absolute_data_path
            if directory is None:
                raise RuntimeError("the session was never started")
            export_with_progress(video, directory / "camera", progress)
