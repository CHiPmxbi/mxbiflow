from collections.abc import Mapping

from ..audioplayer import AudioPlayer
from ..audioplayer.frequency_response_table import FrequencyResponseTable
from ..detector.detector import Detector
from ..eyetracker.eyetracker import Eyetracker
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
    ) -> None:
        self._screen_size = screen_size
        self._rewarders = rewarders
        self._detectors = detectors
        self._eyetrackers = eyetrackers
        self._aplayer = AudioPlayer(frequency_response_table=frequency_response_table)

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
        for rewarder in self._rewarders.values():
            rewarder.open()
        for detector in self._detectors.values():
            detector.begin()
        for eyetracker in self._eyetrackers.values():
            eyetracker.begin()

    def quit(self) -> None:
        """Stop all eyetrackers and detectors, and close all rewarders."""
        for eyetracker in self._eyetrackers.values():
            eyetracker.quit()
        for detector in self._detectors.values():
            detector.quit()
        for rewarder in self._rewarders.values():
            rewarder.close()

    @property
    def screen_size(self) -> Screen:
        return self._screen_size

    @property
    def aplayer(self) -> AudioPlayer:
        return self._aplayer
