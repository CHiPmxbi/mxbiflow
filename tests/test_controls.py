"""What the operator's actions change, and what they reply when they cannot."""

import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any, ClassVar
from unittest.mock import Mock, patch

import pygame
from pygame import Event, Surface
from sessions import session_of
from subjects import make_subject

from mxbiflow.bootstrap import stage_definitions
from mxbiflow.commands import Reply
from mxbiflow.core.context import MXBIFlow
from mxbiflow.driver import MXBI
from mxbiflow.gameloop.controls import Controls
from mxbiflow.gameloop.scheduler import Scheduler
from mxbiflow.models.session_config import SessionConfig
from mxbiflow.models.stage_config import StageConfig, StageLevel
from mxbiflow.scene import Scene, SceneManager


class Level(StageLevel):
    size: float


class TouchConfig(StageConfig[Level]):
    pass


class Plain(Scene):
    """A stage that declares no levels."""

    def start(self) -> None:
        self._running = True

    def quit(self) -> None:
        self._running = False

    def handle_event(self, event: Event) -> None: ...

    def update(self, dt_s: float) -> None: ...

    def draw(self, screen: Surface) -> None: ...


class Touch(Plain):
    config_model = TouchConfig


class Listed(Plain):
    level_table: ClassVar[dict[str, list[int]]] = {"default": [1, 2]}


TWO_LEVELS = {"levels": [{"id": 1, "size": 0.4}, {"id": 2, "size": 0.3}]}


class ControlsTests(unittest.TestCase):
    def start(
        self,
        *,
        stage: str = "touch",
        level: int = 1,
        own: dict[str, dict[str, Any]] | None = None,
        present: bool = True,
        data_root: Path = Path("unused"),
    ) -> Controls:
        config = SessionConfig(
            unknown_animal_as="mira",
            subjects=(
                make_subject("mira", "tag", stage=stage, level=level, stages=own),
            ),
            stage_order=("plain", "touch", "unregistered"),
            stage_configs={"touch": TWO_LEVELS},
        )
        self.scenes = SceneManager()
        self.scenes.register([Plain, Touch, Listed])
        self.session = session_of(
            config, stages=stage_definitions(self.scenes, config), data_root=data_root
        )
        self.animal = self.session.animals["mira"]
        if present:
            self.session.set_current_animal("mira")
        self.mxbi = Mock(spec=MXBI)
        mxbiflow = MXBIFlow(self.session, self.mxbi)
        self.scheduler = Scheduler(mxbiflow, self.scenes)
        return Controls(mxbiflow, self.scheduler, self.scenes)

    def shown(self) -> Scene | None:
        self.scheduler.update()
        self.scenes.apply_pending()
        return self.scenes.current

    def test_a_level_change_creates_the_scene_again(self) -> None:
        controls = self.start()

        self.assertEqual(controls.level_up(), Reply())
        self.assertEqual(self.animal.current_stage.level, 2)
        self.assertIsInstance(self.shown(), Touch)
        self.assertEqual(controls.level_down(), Reply())
        self.assertEqual(self.animal.current_stage.level, 1)

    def test_levels_end_at_the_first_and_the_last(self) -> None:
        for stage in ("touch", "listed"):
            with self.subTest(stage):
                down = self.start(stage=stage, level=1).level_down()
                self.assertEqual(
                    down, Reply(ok=False, message=f"{stage} has no level 0")
                )
                self.assertEqual(self.animal.current_stage.level, 1)

                up = self.start(stage=stage, level=2).level_up()
                self.assertEqual(up, Reply(ok=False, message=f"{stage} has no level 3"))
                self.assertEqual(self.animal.current_stage.level, 2)
                self.assertIsNone(self.shown())

    def test_the_animals_own_levels_count(self) -> None:
        own = {"touch": {"levels": [{"id": 3, "size": 0.2}]}}
        controls = self.start(level=2, own=own)

        self.assertTrue(controls.level_up().ok)
        self.assertFalse(controls.level_up().ok)
        self.assertEqual(self.animal.current_stage.level, 3)

    def test_a_stage_without_levels_only_ends_at_zero(self) -> None:
        controls = self.start(stage="plain", level=0)

        self.assertFalse(controls.level_down().ok)
        self.assertTrue(controls.level_up().ok)
        self.assertEqual(self.animal.current_stage.level, 1)

    def test_without_an_animal_nothing_changes(self) -> None:
        controls = self.start(present=False)

        for action in (
            controls.level_up,
            controls.level_down,
            controls.next_stage,
            controls.prev_stage,
            lambda: controls.switch_stage("plain"),
        ):
            self.assertEqual(
                action(), Reply(ok=False, message="no animal is at the device")
            )
        self.assertEqual(self.animal.current_stage_name, "touch")
        self.assertEqual(self.animal.current_stage.level, 1)

    def test_stages_follow_the_stage_order(self) -> None:
        controls = self.start(stage="plain", level=0)

        self.assertIn("no previous stage", controls.prev_stage().message or "")
        self.assertTrue(controls.next_stage().ok)
        self.assertEqual(self.animal.current_stage_name, "touch")
        self.assertIsInstance(self.shown(), Touch)
        self.assertIn("no stage unregistered", controls.next_stage().message or "")
        self.assertEqual(self.animal.current_stage_name, "touch")
        self.assertTrue(controls.prev_stage().ok)
        self.assertEqual(self.animal.current_stage_name, "plain")

    def test_switch_stage_takes_any_registered_stage(self) -> None:
        controls = self.start()

        self.assertTrue(controls.switch_stage("listed").ok)
        self.assertIsInstance(self.shown(), Listed)
        self.assertFalse(controls.switch_stage("unregistered").ok)
        self.assertEqual(self.animal.current_stage_name, "listed")

    def test_reward_says_how_much(self) -> None:
        reply = self.start().reward(300)

        self.mxbi.rewarder.give_reward.assert_called_once_with(300)
        self.assertEqual(reply, Reply(message="gave a 300 ms reward"))

    def test_quit_is_only_a_request(self) -> None:
        controls = self.start()
        self.assertFalse(controls.quit_requested)

        controls.quit()

        self.assertTrue(controls.quit_requested)

    def test_a_screenshot_is_what_the_window_shows(self) -> None:
        with TemporaryDirectory() as directory:
            controls = self.start(data_root=Path(directory))
            self.session.start()

            with patch.object(pygame.display, "get_surface", return_value=None):
                self.assertFalse(controls.screenshot().ok)
            with patch.object(
                pygame.display, "get_surface", return_value=Surface((4, 3))
            ):
                self.assertEqual(controls.screenshot(), Reply())

            (image,) = self.session.absolute_screenshot_data_path.iterdir()
            self.assertEqual(pygame.image.load(image).get_size(), (4, 3))


if __name__ == "__main__":
    unittest.main()
