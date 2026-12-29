"""What ``Game`` opens, when, and that it closes all of it again."""

import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

import pygame
from pygame import Event, Surface
from sessions import session_of

from mxbiflow.core.configuration import Configuration
from mxbiflow.core.path import get_data_dir_path, get_run_config_path, set_base_path
from mxbiflow.driver import MXBI, MXBIModel
from mxbiflow.driver.screen import Screen
from mxbiflow.errors import RunRefused
from mxbiflow.gameloop.detector_bridge import DetectorBridge
from mxbiflow.gameloop.game import Game
from mxbiflow.models.session_config import SessionConfig
from mxbiflow.scene import Scene, SceneManager

WHITE = (255, 255, 255)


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
        screen.fill(WHITE)


def press_q() -> None:
    pygame.event.post(Event(pygame.KEYDOWN, key=pygame.K_q))


class GameTests(unittest.TestCase):
    def setUp(self) -> None:
        self.query_audio = self.enterContext(
            patch(
                "sounddevice.query_devices",
                return_value={"default_samplerate": 48000.0},
            )
        )
        self.audio_stream = self.enterContext(patch("sounddevice.OutputStream"))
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

    def choose_fallback(self) -> None:
        self.session = session_of(
            SessionConfig(fault_fallback="fallback"), data_root=get_data_dir_path()
        )

    def assert_closed(self) -> None:
        self.rewarder.close.assert_called_once_with()
        self.detector.quit.assert_called_once_with()
        self.assertFalse(pygame.display.get_init())

    def test_default_session_never_queries_the_audio_device(self) -> None:
        with self.game() as game, self.assertRaisesRegex(RuntimeError, "enable_audio"):
            _ = game.mxbiflow.mxbi.aplayer.format
        self.query_audio.assert_not_called()
        self.audio_stream.assert_not_called()

    def enable_audio(self) -> None:
        config = SessionConfig(enable_audio=True)
        self.configuration = Configuration(session=config, hardware=MXBIModel())
        self.session = session_of(config, data_root=get_data_dir_path())

    def test_audio_session_opens_one_output_and_closes_it_at_exit(self) -> None:
        self.enable_audio()
        with self.game() as game:
            self.assertEqual(game.mxbiflow.mxbi.aplayer.format.sample_rate_hz, 48000)
            game.mxbiflow.mxbi.aplayer.cancel_all()
            self.audio_stream.return_value.close.assert_not_called()
        self.audio_stream.assert_called_once()
        self.audio_stream.return_value.close.assert_called_once()

    def test_audio_failure_refuses_session_before_start(self) -> None:
        self.enable_audio()
        self.audio_stream.side_effect = RuntimeError("no audio device")
        with self.assertRaisesRegex(RunRefused, "no audio device"), self.game():
            self.fail("session should not start")
        self.assertIsNone(self.session.start_at)
        self.assert_closed()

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
            game.run()

            self.assert_closed()
            self.assertIsNotNone(self.session.end_at)
            assert self.session.end_at
            self.assertEqual(
                (self.session.absolute_data_path / ".normal-end").read_text(),
                self.session.end_at.isoformat(),
            )

        self.assert_closed()

    def test_update_and_result(self) -> None:
        from dataclasses import fields

        with self.game() as game:
            self.assertIsNone(game.session.state.current_scene)
            self.assertFalse(hasattr(game, "commands"))
            poll = Mock(side_effect=game.controls.quit)
            result = game.run(on_update=poll)
        poll.assert_called_once_with()
        self.assertEqual(
            [f.name for f in fields(result)], ["path", "started_at", "ended_at"]
        )
        self.assertTrue((result.path / "session.json").exists())
        self.assertLessEqual(result.started_at, result.ended_at)
        self.assert_closed()

    def test_play_needs_the_with_block(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "with game"):
            self.game().run()

        self.assertFalse(get_run_config_path().exists())

    def test_crash_and_interrupt_close_immediately(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "boom"), self.game(Crashing) as game:
            game.run()
        self.assert_closed()
        self.assertFalse((self.session.absolute_data_path / ".normal-end").exists())

    def test_ctrl_c_releases_devices(self) -> None:
        with self.assertRaises(KeyboardInterrupt), self.game() as game:
            game.run(on_update=Mock(side_effect=KeyboardInterrupt))
        self.assert_closed()

    def test_an_error_before_play_closes_the_rig(self) -> None:
        with self.assertRaisesRegex(ValueError, "refused"), self.game():
            raise ValueError("refused")

        self.assert_closed()
        self.assertIsNotNone(self.session.end_at)

    def test_hardware_that_does_not_open_takes_no_session_number(self) -> None:
        self.detector.begin.side_effect = OSError("no port")

        with (
            self.assertLogs("mxbiflow", level="ERROR"),
            self.assertRaisesRegex(RunRefused, "does not open: no port"),
            self.game(),
        ):
            self.fail("the block does not run")

        self.assert_closed()
        self.assertEqual(self.session.session_id, 0)

    def test_a_rewarder_that_does_not_open_is_not_closed(self) -> None:
        self.rewarder.open.side_effect = RuntimeError("no pin")

        with (
            self.assertLogs("mxbiflow", level="ERROR"),
            self.assertRaisesRegex(RunRefused, "no pin"),
            self.game(),
        ):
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
            game.run()

        self.assert_closed()


if __name__ == "__main__":
    unittest.main()
