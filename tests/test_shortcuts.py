import unittest
from unittest.mock import Mock, call

import pygame

from mxbiflow.driver.detector.mock_detector import MockDetector
from mxbiflow.gameloop.controls import Controls
from mxbiflow.gameloop.detector_bridge import DetectorBridge
from mxbiflow.gameloop.shortcuts import handle_key


class HandleKeyTests(unittest.TestCase):
    def setUp(self) -> None:
        self.controls = Mock(spec=Controls)
        self.detector = MockDetector()
        self.bridge = DetectorBridge(
            self.detector, {"rfid-a": "animal-a", "rfid-b": "animal-b"}
        )

    def press(self, *keys: int) -> None:
        for key in keys:
            handle_key(key, self.controls, self.bridge)

    def test_keys_run_the_operators_actions(self) -> None:
        self.press(
            pygame.K_ESCAPE,
            pygame.K_q,
            pygame.K_c,
            pygame.K_LEFTBRACKET,
            pygame.K_RIGHTBRACKET,
            pygame.K_COMMA,
            pygame.K_PERIOD,
        )

        self.assertEqual(
            self.controls.mock_calls,
            [
                call.quit(),
                call.quit(),
                call.screenshot(),
                call.level_down(),
                call.level_up(),
                call.prev_stage(),
                call.next_stage(),
            ],
        )

    def test_digits_and_l_move_a_mock_animal(self) -> None:
        self.press(pygame.K_0)
        self.assertEqual(self.detector.current_animal, "rfid-a")
        self.press(pygame.K_1)
        self.assertEqual(self.detector.current_animal, "rfid-b")
        self.press(pygame.K_l)
        self.assertIsNone(self.detector.current_animal)

    def test_other_keys_do_nothing(self) -> None:
        self.press(pygame.K_a, pygame.K_6, pygame.K_SPACE)

        self.assertEqual(self.controls.mock_calls, [])
        self.assertIsNone(self.detector.current_animal)


class DetectorBridgeManualEmitTests(unittest.TestCase):
    def test_manual_emit_by_index_resolves_animal_map_order(self) -> None:
        detector = MockDetector()
        bridge = DetectorBridge(detector, {"rfid-a": "animal-a", "rfid-b": "animal-b"})

        bridge.manual_emit_by_index(0)
        self.assertEqual(detector.current_animal, "rfid-a")

        bridge.manual_emit_by_index(1)
        self.assertEqual(detector.current_animal, "rfid-b")

    def test_manual_emit_by_index_out_of_range_is_noop(self) -> None:
        detector = MockDetector()
        bridge = DetectorBridge(detector, {"rfid-a": "animal-a"})

        bridge.manual_emit_by_index(5)

        self.assertIsNone(detector.current_animal)


if __name__ == "__main__":
    unittest.main()
