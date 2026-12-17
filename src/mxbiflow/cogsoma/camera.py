"""The rig camera, as an experiment's ``main`` uses it (#350)."""

from datetime import timedelta

from ..gameloop.game import Game
from .active_run import active_run
from .archive.camera_recording import CameraRecording, CameraVideo, export_recording
from .dto.remote import CameraConfig
from .finishing import finishing
from .report.run_end import FinishStep, RunEnd, RunEndStep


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
            recording.start()
            self._recording = recording
        active_run().camera = self

    def stop(self) -> CameraVideo | None:
        """Stop recording and return the video, ``None`` when there is none."""
        recording, self._recording = self._recording, None
        if recording is None or self._config is None:
            return None
        return recording.stop(
            self._game.mxbiflow.trials,
            capture_latency=timedelta(milliseconds=self._config.capture_latency_ms),
        )

    def export(self, video: CameraVideo | None) -> None:
        """Export ``video`` into ``camera/`` in the run's data directory.

        For an experiment that does not record in CogMatrix, which uploads it
        otherwise. A failed export leaves the recording to MediaMTX's retention.
        """
        if video is not None:
            finishing(self._game).run(self.export_step(video))

    def export_step(self, video: CameraVideo) -> FinishStep:
        """The same for a run that crashed, for :mod:`.failures`."""

        def run(run_end: RunEnd) -> None:
            directory = self._game.session.absolute_data_path
            if directory is None:
                raise RuntimeError("the session was never started")
            total = sum(s.stat().st_size for s in video.segments if s.is_file())
            run_end.start(RunEndStep.EXPORT_RECORDING, done=0, total=total, unit=True)
            written = 0

            def count_written(size: int) -> None:
                nonlocal written
                written += size
                run_end.progress(RunEndStep.EXPORT_RECORDING, written)

            export_recording(video, directory / "camera", on_bytes=count_written)
            run_end.done(RunEndStep.EXPORT_RECORDING)

        return FinishStep((RunEndStep.EXPORT_RECORDING,), run)
