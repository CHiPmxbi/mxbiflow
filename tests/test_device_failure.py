"""That an error in a device's thread reaches the game loop."""

import time
import unittest
from collections.abc import Callable
from unittest.mock import Mock

from mxbiflow.driver.detector import (
    BeambreakContinuousDetector,
    FusionContinuousDetector,
    RFIDContinuousDetector,
)
from mxbiflow.driver.rewarder.pump_rewarder import PumpRewarder
from mxbiflow.errors import DeviceFailed


def raised(check: Callable[[], None]) -> DeviceFailed | None:
    """What ``check`` raises within two seconds."""
    end = time.monotonic() + 2
    while time.monotonic() < end:
        try:
            check()
        except DeviceFailed as error:
            return error
        time.sleep(0.01)
    return None


class DeviceFailureTests(unittest.TestCase):
    def setUp(self) -> None:
        self.reader = Mock()
        self.reader.read.return_value = None
        self.sensor = Mock()
        self.sensor.read.return_value = False

    def test_a_detector_whose_device_fails_says_so(self) -> None:
        self.reader.read.side_effect = RuntimeError("reader gone")
        for detector in (
            RFIDContinuousDetector(self.reader),
            FusionContinuousDetector(self.reader, self.sensor),
        ):
            with self.subTest(type(detector).__name__):
                detector.check()
                with self.assertLogs("mxbiflow", level="ERROR"):
                    detector.begin()
                    error = raised(detector.check)
                detector.quit()
                self.assertIn("reader gone", str(error))

    def test_a_beam_sensor_that_fails(self) -> None:
        self.sensor.read.side_effect = OSError("pin gone")
        detector = BeambreakContinuousDetector(self.sensor)
        with self.assertLogs("mxbiflow", level="ERROR"):
            detector.begin()
            error = raised(detector.check)
        detector.quit()

        self.assertEqual(str(error), "the beam detector failed: pin gone")

    def test_a_pump_that_fails(self) -> None:
        pump = Mock()
        rewarder = PumpRewarder(pump)
        rewarder.give_reward(1)
        rewarder.check()

        pump.start.side_effect = OSError("no current")
        with self.assertLogs("mxbiflow", level="ERROR"):
            rewarder.give_reward(1)
            error = raised(rewarder.check)
        rewarder.close()

        self.assertEqual(str(error), "the reward pump failed: no current")


if __name__ == "__main__":
    unittest.main()
