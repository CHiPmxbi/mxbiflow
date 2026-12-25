"""What ``Game`` opens, when, and that it closes all of it again."""

import signal
import tempfile
import unittest
from collections.abc import Callable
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
from mxbiflow.errors import DeviceFailed, RunRefused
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

    def fail_and_stop(
        self, game: Game, error: type[Exception], stop: Callable[[], object] = press_q
    ) -> None:
        """Play ``game`` until it fails with ``error``, then ``stop`` the run."""
        with self.assertRaises(error), game:
            try:
                game.play()
            finally:
                # The services report now, while the animals see no desktop.
                self.assertIsNotNone(self.session.end_at)
                self.assertTrue(pygame.display.get_init())
                self.rewarder.close.assert_not_called()
                stop()
        self.assert_closed()

    def shown(self) -> tuple[int, ...]:
        """The colour in the middle of the window."""
        window = pygame.display.get_surface()
        assert window is not None
        return tuple(window.get_at((100, 50)))[:3]

    def test_after_a_crash_the_screen_is_black_until_a_person_stops_the_run(
        self,
    ) -> None:
        for name, stop in {
            "q": press_q,
            "the window": lambda: pygame.event.post(Event(pygame.QUIT)),
            "systemd": lambda: signal.raise_signal(signal.SIGTERM),
        }.items():
            with self.subTest(name):
                self.setUp()

                def stop_black(stop: Callable[[], object] = stop) -> None:
                    self.assertEqual(self.shown(), (0, 0, 0))
                    stop()

                self.fail_and_stop(self.game(Crashing), RuntimeError, stop_black)

    def test_the_chosen_scene_stays_after_a_failed_device(self) -> None:
        self.choose_fallback()
        self.detector.check.side_effect = DeviceFailed("the reader is gone")
        frames: list[int] = []

        def stop_later() -> None:
            self.assertEqual(self.shown(), WHITE)
            frames.append(Fallback.frames)
            pygame.time.set_timer(pygame.QUIT, 200, loops=1)

        self.fail_and_stop(self.game(), DeviceFailed, stop_later)

        self.assertGreater(Fallback.frames, frames[0] + 1)

    def test_a_chosen_scene_that_fails_goes_black(self) -> None:
        for method in ("start", "update", "draw"):
            with (
                self.subTest(method),
                patch.object(Fallback, method, side_effect=RuntimeError("no animal")),
            ):
                self.setUp()
                self.choose_fallback()

                def stop_black() -> None:
                    self.assertEqual(self.shown(), (0, 0, 0))
                    press_q()

                self.fail_and_stop(self.game(Crashing), RuntimeError, stop_black)

    def test_a_crashed_stage_does_nothing_afterwards(self) -> None:
        self.choose_fallback()
        game = self.game(Crashing)
        reward = Mock()
        game.mxbiflow.timer.after(1, reward)

        self.fail_and_stop(
            game, RuntimeError, lambda: pygame.time.set_timer(pygame.QUIT, 100, loops=1)
        )

        reward.assert_not_called()

    def test_an_error_after_play_opens_a_black_window(self) -> None:
        game = self.game()
        screens: list[tuple[int, ...]] = []

        def flip() -> None:
            screens.append(self.shown())
            press_q()

        with (
            self.assertLogs("mxbiflow", level="ERROR"),
            self.assertRaisesRegex(RuntimeError, "late"),
            game,
        ):
            game.controls.quit()
            game.play()
            self.assert_closed()
            with_flip = patch("pygame.display.flip", side_effect=flip)
            with_flip.start()
            self.addCleanup(with_flip.stop)
            raise RuntimeError("late")

        self.assertEqual(screens[0], (0, 0, 0))
        self.assert_closed()

    def test_ctrl_c_does_not_wait(self) -> None:
        game = self.game()
        with (
            patch.object(Waiting, "update", side_effect=KeyboardInterrupt),
            self.assertRaises(KeyboardInterrupt),
            game,
        ):
            game.play()

        self.assert_closed()

    def test_a_run_systemd_ends_does_not_wait_after_an_error(self) -> None:
        with (
            self.assertRaisesRegex(RuntimeError, "late"),
            patch.object(
                Waiting,
                "update",
                side_effect=lambda _: signal.raise_signal(signal.SIGTERM),
            ),
            self.game() as game,
        ):
            game.play()
            raise RuntimeError("late")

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
            try:
                game.play()
            finally:
                press_q()

        self.assert_closed()


if __name__ == "__main__":
    unittest.main()
