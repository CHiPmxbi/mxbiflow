"""What a person can do to a run, at the keyboard and from cogmote."""

from datetime import UTC, datetime

import pygame

from ..commands import Reply
from ..core.context import MXBIFlow
from ..models.animal import Animal
from ..models.stage_config import DEFAULT_KEY, LEVELS_KEY, merge_overrides, rows_of
from ..scene import SceneManager
from ..utils.logger import logger
from .scheduler import Scheduler

_NO_ANIMAL = "no animal is at the device"


class Controls:
    """The actions of the run's operator.

    Each one replies what it did, or ``ok=False`` with the reason when it changed
    nothing. Level and stage actions are for the animal at the device.
    """

    def __init__(
        self, mxbiflow: MXBIFlow, scheduler: Scheduler, scene_manager: SceneManager
    ) -> None:
        self._mxbiflow = mxbiflow
        self._session = mxbiflow.session
        self._scheduler = scheduler
        self._scenes = scene_manager.scenes
        self._quit_requested = False

    @property
    def quit_requested(self) -> bool:
        return self._quit_requested

    def quit(self) -> Reply:
        """End the run after the current frame."""
        self._quit_requested = True
        return Reply()

    def level_up(self) -> Reply:
        return self._change_level(1)

    def level_down(self) -> Reply:
        return self._change_level(-1)

    def next_stage(self) -> Reply:
        """Move the animal to the next stage of the session's ``stage_order``."""
        if self._session.current_animal is None:
            return _refused(_NO_ANIMAL)
        stage = self._session.next_stage
        if stage is None:
            return _refused("the stage order has no next stage")
        return self.switch_stage(stage)

    def prev_stage(self) -> Reply:
        """Move the animal to the previous stage of the session's ``stage_order``."""
        if self._session.current_animal is None:
            return _refused(_NO_ANIMAL)
        stage = self._session.prev_stage
        if stage is None:
            return _refused("the stage order has no previous stage")
        return self.switch_stage(stage)

    def switch_stage(self, stage: str) -> Reply:
        """Move the animal to any registered stage."""
        if self._session.current_animal is None:
            return _refused(_NO_ANIMAL)
        if stage not in self._scenes:
            return _refused(f"the experiment has no stage {stage}")
        self._session.set_current_stage(stage)
        self._scheduler.refresh()
        return Reply()

    def reward(self, duration_ms: int) -> Reply:
        """Give a reward on rewarder 0."""
        self._mxbiflow.mxbi.rewarder.give_reward(duration_ms)
        return Reply(message=f"gave a {duration_ms} ms reward")

    def screenshot(self) -> Reply:
        """Save what the window shows in the session's screenshot directory."""
        window = pygame.display.get_surface()
        if window is None:
            return _refused("the window is not open")
        directory = self._session.absolute_screenshot_data_path
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"screen_{datetime.now(UTC):%Y%m%d_%H%M%S_%f}.png"
        pygame.image.save(window, path)
        logger.info("screen captured: %s", path)
        return Reply()

    def _change_level(self, change: int) -> Reply:
        animal = self._session.current_animal
        if animal is None:
            return _refused(_NO_ANIMAL)
        level = animal.current_stage.level + change
        levels = self._levels(animal)
        if level < 0 or (levels and level not in levels):
            return _refused(f"{animal.current_stage_name} has no level {level}")
        if change > 0:
            self._session.level_up()
        else:
            self._session.level_down()
        self._scheduler.refresh()
        return Reply()

    def _levels(self, animal: Animal) -> list[int]:
        """The levels of the animal's stage, empty when the stage declares none."""
        scene = self._scenes[animal.current_stage_name]
        if scene.config_model is None:
            return scene.level_ids()
        document = scene.config_document(self._session)
        config = merge_overrides(document[DEFAULT_KEY], document.get(animal.name, {}))
        return [row["id"] for row in rows_of(config.get(LEVELS_KEY, []))]


def _refused(reason: str) -> Reply:
    logger.warning("operator action not done: %s", reason)
    return Reply(ok=False, message=reason)
