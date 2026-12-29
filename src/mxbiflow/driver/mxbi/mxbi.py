from collections.abc import Mapping
from contextlib import ExitStack

from ..audioplayer import AudioPlayer
from ..audioplayer.frequency_response_table import FrequencyResponseTable
from ..detector.detector import Detector
from ..eyetracker.eyetracker import Eyetracker
from ..peripheral.camera import Camera
from ..rewarder.rewarder import Rewarder
from ..screen import Screen


class MXBI:
    """The rig's hardware, each kind of device by its ID."""

    def __init__(
        self,
        screen_size: Screen,
        rewarders: Mapping[int, Rewarder],
        detectors: Mapping[int, Detector],
        eyetrackers: Mapping[int, Eyetracker],
        frequency_response_table: FrequencyResponseTable | None = None,
        aplayer: AudioPlayer | None = None,
        camera: Camera | None = None,
    ) -> None:
        self.camera = camera
        self._screen_size = screen_size
        self._rewarders = rewarders
        self._detectors = detectors
        self._eyetrackers = eyetrackers
        self._open_rewarders: list[Rewarder] = []
        self._open_eyetrackers: list[Eyetracker] = []
        self._aplayer = aplayer or AudioPlayer(
            frequency_response_table=frequency_response_table
        )

    @property
    def rewarder(self) -> Rewarder:
        rewarder = self._rewarders.get(0)
        if rewarder is None:
            raise RuntimeError("No rewarder with id 0 found")
        return rewarder

    def get_rewarder(self, rewarder_id: int) -> Rewarder:
        rewarder = self._rewarders.get(rewarder_id)
        if rewarder is None:
            raise RuntimeError(f"No rewarder with id {rewarder_id} found")
        return rewarder

    @property
    def detector(self) -> Detector:
        detector = self._detectors.get(0)
        if detector is None:
            raise RuntimeError("No detector with id 0 found")
        return detector

    def get_detector(self, detector_id: int) -> Detector:
        detector = self._detectors.get(detector_id)
        if detector is None:
            raise RuntimeError(f"No detector with id {detector_id} found")
        return detector

    @property
    def eyetracker(self) -> Eyetracker | None:
        """Return the eyetracker with id 0, or ``None`` when not configured."""
        return self._eyetrackers.get(0)

    def get_eyetracker(self, eyetracker_id: int) -> Eyetracker:
        eyetracker = self._eyetrackers.get(eyetracker_id)
        if eyetracker is None:
            raise RuntimeError(f"No eyetracker with id {eyetracker_id} found")
        return eyetracker

    def begin(self) -> None:
        """Start all detectors and eyetrackers, and open all rewarders."""
        if self.camera:
            self.camera.clear_overlay()
        for rewarder in self._rewarders.values():
            rewarder.open()
            self._open_rewarders.append(rewarder)
        for detector in self._detectors.values():
            detector.begin()
        for eyetracker in self._eyetrackers.values():
            eyetracker.begin()
            self._open_eyetrackers.append(eyetracker)

    def check(self) -> None:
        """Raise ``DeviceFailed`` when a rewarder or a detector stopped working."""
        for rewarder in self._rewarders.values():
            rewarder.check()
        for detector in self._detectors.values():
            detector.check()

    def quit(self) -> None:
        """Stop the detectors, and the eyetrackers and rewarders that ``begin`` opened.

        Every device is closed, even when another one fails to.
        """
        with ExitStack() as closing:
            closing.callback(self._aplayer.close)
            if self.camera:
                closing.callback(self.camera.close)
            for rewarder in self._open_rewarders:
                closing.callback(rewarder.close)
            # All of them: a detector that failed to begin can hold one of its devices.
            for detector in self._detectors.values():
                closing.callback(detector.quit)
            for eyetracker in self._open_eyetrackers:
                closing.callback(eyetracker.quit)
        self._open_rewarders.clear()
        self._open_eyetrackers.clear()

    @property
    def screen_size(self) -> Screen:
        return self._screen_size

    @property
    def aplayer(self) -> AudioPlayer:
        return self._aplayer
