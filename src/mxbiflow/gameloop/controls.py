"""What a person can do to a run, at the keyboard or from the experiment."""

from dataclasses import dataclass
from datetime import UTC, datetime

import pygame

from ..core.context import MXBIFlow
from ..models.animal import Animal
from ..models.stage_config import StageConfig, for_animal
from ..scene import SceneManager
from ..utils.logger import logger
from .scheduler import Scheduler

_NO_ANIMAL = "no animal is at the device"


@dataclass(frozen=True)
class ActionResult:
    ok: bool = True
    message: str | None = None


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

    def quit(self) -> ActionResult:
        """End the run after the current frame."""
        self._quit_requested = True
        return ActionResult()

    def level_up(self) -> ActionResult:
        animal = self._session.current_animal
        if animal is None:
            return _refused(_NO_ANIMAL)
        levels = animal.current_stage.progress
        if levels is None:
            return _refused(f"{animal.current_stage_name} has no levels")
        if not levels.level_up(last_level=self._last_level(animal)):
            return _refused(
                f"{animal.current_stage_name} has no level {levels.level + 1}"
            )
        self._scheduler.refresh()
        return ActionResult()

    def level_down(self) -> ActionResult:
        animal = self._session.current_animal
        if animal is None:
            return _refused(_NO_ANIMAL)
        levels = animal.current_stage.progress
        if levels is None:
            return _refused(f"{animal.current_stage_name} has no levels")
        if not levels.level_down():
            return _refused(f"{animal.current_stage_name} has no level 0")
        self._scheduler.refresh()
        return ActionResult()

    def next_stage(self) -> ActionResult:
        """Move the animal to the next stage of the session's ``stage_order``."""
        if self._session.current_animal is None:
            return _refused(_NO_ANIMAL)
        stage = self._session.next_stage
        if stage is None:
            return _refused("the stage order has no next stage")
        return self.switch_stage(stage)

    def prev_stage(self) -> ActionResult:
        """Move the animal to the previous stage of the session's ``stage_order``."""
        if self._session.current_animal is None:
            return _refused(_NO_ANIMAL)
        stage = self._session.prev_stage
        if stage is None:
            return _refused("the stage order has no previous stage")
        return self.switch_stage(stage)

    def switch_stage(self, stage: str) -> ActionResult:
        """End the running trial and move the animal to any registered stage."""
        if self._session.current_animal is None:
            return _refused(_NO_ANIMAL)
        if stage not in self._scenes:
            return _refused(f"the experiment has no stage {stage}")
        self._scheduler.end_trial()
        self._session.set_current_stage(stage)
        self._scheduler.refresh()
        return ActionResult()

    def reward(self, duration_ms: int) -> ActionResult:
        """Give a reward on rewarder 0."""
        self._mxbiflow.mxbi.rewarder.give_reward(duration_ms)
        return ActionResult(message=f"gave a {duration_ms} ms reward")

    def screenshot(self) -> ActionResult:
        """Save what the window shows in the session's screenshot directory."""
        window = pygame.display.get_surface()
        if window is None:
            return _refused("the window is not open")
        directory = self._session.absolute_screenshot_data_path
        directory.mkdir(parents=True, exist_ok=True)
        path = directory / f"screen_{datetime.now(UTC):%Y%m%d_%H%M%S_%f}.png"
        pygame.image.save(window, path)
        logger.info("screen captured: %s", path)
        return ActionResult()

    def _last_level(self, animal: Animal) -> int:
        """The last level of the animal's stage, its own levels included."""
        scene = self._scenes[animal.current_stage_name]
        model = scene.config_model
        if model is None or not issubclass(model, StageConfig):
            raise TypeError(f"{scene.__name__} has no level table")
        document = scene.config_document(self._session)
        return for_animal(model, document, animal.name).last_level


def _refused(reason: str) -> ActionResult:
    logger.warning("operator action not done: %s", reason)
    return ActionResult(ok=False, message=reason)
