"""What ``Game`` opens, when, and that it closes all of it again."""

import signal
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import pygame
from pygame import Event, Surface
from sessions import session_of
from subjects import make_subject

from mxbiflow.core.configuration import Configuration
from mxbiflow.core.path import get_data_dir_path, get_run_config_path, set_base_path
from mxbiflow.driver import MXBI, MXBIModel
from mxbiflow.driver.screen import Screen
from mxbiflow.errors import DeviceFailed
from mxbiflow.gameloop.detector_bridge import DetectorBridge
from mxbiflow.gameloop.game import Game
from mxbiflow.models.session_config import SessionConfig
from mxbiflow.scene import Scene, SceneManager


class Waiting(Scene):
    def start(self) -> None:
        self._running = True

    def quit(self) -> None:
        self._running = False

    def handle_event(self, event: Event) -> None: ...

    def update(self, dt_s: float) -> None: ...

    def draw(self, screen: Surface) -> None: ...


class Crashing(Waiting):
    def update(self, dt_s: float) -> None:
        raise RuntimeError("boom")


class Fallback(Waiting):
    frames = 0

    def draw(self, screen: Surface) -> None:
        type(self).frames += 1


class GameTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.addCleanup(pygame.display.quit)
        set_base_path(Path(directory.name))
        self.rewarder = Mock()
        self.detector = Mock()
        self.configuration = Configuration(
            session=SessionConfig(), hardware=MXBIModel()
        )
        self.session = session_of(
            self.configuration.session, data_root=get_data_dir_path()
        )

    def game(self, scene: type[Scene] = Waiting) -> Game:
        scenes = SceneManager()
        scenes.register({"idle": scene, "fallback": Fallback})
        scenes.fault_fallback = "fallback"
        scenes.default_scene = "idle"
        mxbi = MXBI(
            screen_size=Screen(200, 100),
            rewarders={0: self.rewarder},
            detectors={0: self.detector},
            eyetrackers={},
        )
        return Game(
            self.configuration,
            self.session,
            scenes,
            DetectorBridge(self.detector, {}),
            mxbi,
        )

    def assert_closed(self) -> None:
        self.rewarder.close.assert_called_once_with()
        self.detector.quit.assert_called_once_with()
        self.assertFalse(pygame.display.get_init())

    def test_creating_it_opens_nothing(self) -> None:
        self.game()

        self.rewarder.open.assert_not_called()
        self.detector.begin.assert_not_called()
        self.assertFalse(pygame.display.get_init())
        self.assertIsNone(self.session.start_at)

    def test_with_opens_the_rig_once_and_starts_the_session(self) -> None:
        with self.game():
            self.rewarder.open.assert_called_once_with()
            self.detector.begin.assert_called_once_with()
            self.assertTrue(pygame.display.get_init())
            self.assertEqual(self.session.session_id, 1)

    def test_play_closes_before_the_block_ends(self) -> None:
        game = self.game()
        with game:
            game.controls.quit()
            game.play()

            self.assert_closed()
            self.assertIsNotNone(self.session.end_at)

        self.assert_closed()

    def test_play_gives_trials_and_takes_commands(self) -> None:
        config = SessionConfig(
            unknown_animal_as="Mira", subjects=(make_subject("Mira", "t1"),)
        )
        self.session = session_of(config, data_root=get_data_dir_path())
        game = self.game()
        publisher, remote_control = Mock(), Mock()

        def poll() -> None:
            game.mxbiflow.publish_trial({"n": 1}, correct=True)
            game.controls.quit()

        remote_control.poll.side_effect = poll
        with game:
            self.session.set_current_animal("Mira")
            game.play(trial_publisher=publisher, remote_control=remote_control)

        publisher.publish.assert_called_once_with({"n": 1}, correct=True)
        remote_control.poll.assert_called_once_with()
        # Their owner closes them.
        publisher.close.assert_not_called()
        remote_control.close.assert_not_called()

    def test_play_needs_the_with_block(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "with game"):
            self.game().play()

        self.assertFalse(get_run_config_path().exists())

    def test_a_crash_closes_the_rig_and_ends_the_session(self) -> None:
        game = self.game(Crashing)
        with game:
            with self.assertRaisesRegex(RuntimeError, "boom"):
                game.play()

            self.assert_closed()
            self.assertIsNotNone(self.session.end_at)

    def test_a_failed_device_ends_the_run_at_once_and_keeps_the_window(self) -> None:
        Fallback.frames = 0
        self.detector.check.side_effect = DeviceFailed("the reader is gone")
        game = self.game()

        with self.assertRaisesRegex(DeviceFailed, "reader is gone"), game:
            try:
                game.play()
            finally:
                self.assertIsNotNone(self.session.end_at)
                self.assertEqual(Fallback.frames, 1)
                self.assertTrue(pygame.display.get_init())
                # The run stays until it is stopped, here by systemd's signal.
                pygame.time.set_timer(pygame.USEREVENT, 100, loops=1)
                with patch.object(
                    Fallback,
                    "handle_event",
                    lambda _, event: (
                        signal.raise_signal(signal.SIGTERM)
                        if event.type == pygame.USEREVENT
                        else None
                    ),
                ):
                    game.__exit__(None, None, None)

        self.assertGreater(Fallback.frames, 1)
        self.assert_closed()

    def test_a_fallback_scene_that_crashes_closes_the_rig(self) -> None:
        self.rewarder.check.side_effect = DeviceFailed("the pump is stuck")
        game = self.game()

        with (
            patch.object(Fallback, "update", side_effect=RuntimeError("boom")),
            self.assertLogs("mxbiflow", level="ERROR"),
            self.assertRaisesRegex(DeviceFailed, "pump is stuck"),
            game,
        ):
            game.play()

        self.assert_closed()

    def test_an_error_before_play_closes_the_rig(self) -> None:
        with self.assertRaisesRegex(ValueError, "refused"), self.game():
            raise ValueError("refused")

        self.assert_closed()
        self.assertIsNotNone(self.session.end_at)

    def test_hardware_that_does_not_open_takes_no_session_number(self) -> None:
        self.detector.begin.side_effect = OSError("no port")

        with self.assertRaisesRegex(OSError, "no port"), self.game():
            self.fail("the block does not run")

        self.assert_closed()
        self.assertEqual(self.session.session_id, 0)

    def test_a_rewarder_that_does_not_open_is_not_closed(self) -> None:
        self.rewarder.open.side_effect = RuntimeError("no pin")

        with self.assertRaisesRegex(RuntimeError, "no pin"), self.game():
            self.fail("the block does not run")

        self.rewarder.close.assert_not_called()
        self.detector.quit.assert_called_once_with()

    def test_a_device_that_does_not_close_hides_neither_the_crash_nor_the_rest(
        self,
    ) -> None:
        self.detector.quit.side_effect = OSError("stuck")
        game = self.game(Crashing)

        with (
            self.assertLogs("mxbiflow", level="ERROR"),
            self.assertRaisesRegex(RuntimeError, "boom"),
            game,
        ):
            game.play()

        self.assert_closed()


if __name__ == "__main__":
    unittest.main()
