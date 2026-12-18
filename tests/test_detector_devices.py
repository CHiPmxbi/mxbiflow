"""When the detectors' devices take their serial port and GPIO pin, and release them."""

import unittest
from unittest.mock import patch

from gpiozero import Device, InputDevice
from gpiozero.pins.mock import MockFactory
from serial import Serial, SerialException

from mxbiflow.driver.detector import (
    BeambreakContinuousDetector,
    FusionContinuousDetector,
)
from mxbiflow.driver.peripheral.beam_break_sensor import RPIIRBreakBeamSensor
from mxbiflow.driver.peripheral.rfid import DorsetLID665v42

PIN = 17


class DetectorDevicesTests(unittest.TestCase):
    def setUp(self) -> None:
        factory = MockFactory()
        pins = patch.object(Device, "pin_factory", factory)
        pins.start()
        self.addCleanup(pins.stop)
        self.addCleanup(factory.reset)

    def assert_pin_free(self) -> None:
        InputDevice(PIN, pull_up=False).close()

    def test_creating_the_devices_takes_nothing(self) -> None:
        with patch.object(Serial, "open") as open_port:
            DorsetLID665v42("test-port", 57600)
            sensor = RPIIRBreakBeamSensor(PIN)

        open_port.assert_not_called()
        self.assert_pin_free()
        sensor.close()

    def test_the_sensor_holds_its_pin_between_open_and_close(self) -> None:
        sensor = RPIIRBreakBeamSensor(PIN)
        for _ in range(2):  # a closed sensor opens again
            sensor.open()
            with self.assertRaises(Exception):  # noqa: B017 - gpiozero's own error
                InputDevice(PIN, pull_up=False)
            self.assertTrue(sensor.read())  # the mocked pin is low: beam broken
            sensor.close()
            self.assert_pin_free()

    def test_a_beam_detector_opens_and_closes_its_sensor(self) -> None:
        detector = BeambreakContinuousDetector(RPIIRBreakBeamSensor(PIN))
        self.assert_pin_free()

        detector.begin()
        with self.assertRaises(Exception):  # noqa: B017 - gpiozero's own error
            InputDevice(PIN, pull_up=False)
        detector.quit()

        self.assert_pin_free()

    def test_a_pin_that_is_taken_releases_the_serial_port(self) -> None:
        taken = InputDevice(PIN, pull_up=False)
        self.addCleanup(taken.close)
        reader = DorsetLID665v42("test-port", 57600)
        detector = FusionContinuousDetector(reader, RPIIRBreakBeamSensor(PIN))

        with (
            patch.object(reader, "open") as open_port,
            patch.object(reader, "close") as close_port,
        ):
            with self.assertRaisesRegex(RuntimeError, "pin 17"):
                detector.begin()
            detector.quit()

        open_port.assert_called_once_with()
        close_port.assert_called_once_with()

    def test_a_port_that_does_not_open_leaves_the_pin_free(self) -> None:
        detector = FusionContinuousDetector(
            DorsetLID665v42("/dev/no-such-port", 57600), RPIIRBreakBeamSensor(PIN)
        )

        with self.assertLogs("mxbiflow.rfid"), self.assertRaises(SerialException):
            detector.begin()
        detector.quit()

        self.assert_pin_free()


if __name__ == "__main__":
    unittest.main()
