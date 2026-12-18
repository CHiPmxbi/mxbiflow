from pygame import Event

from mxbiflow.driver.detector.detector import DetectorEvent

from ..core.context import MXBIFlow
from ..scene import Scene, SceneManager
from ..scene.idle.idle import IDLE
from ..utils.logger import logger, rfid_logger
from .detector_bridge import EVT_DETECTOR, DetectorMsg


class Scheduler:
    """Decides which scene runs next, and creates it."""

    def __init__(
        self,
        mxbiflow: MXBIFlow,
        scene_manager: SceneManager,
    ) -> None:
        self._mxbiflow = mxbiflow
        self._session = mxbiflow.session
        self._scene_manager = scene_manager
        self._scenes = self._scene_manager.scenes

        self._need_refresh = False
        self._pending_animal: str | None = None

    def _switch(self, scene: type[Scene], defer: bool = True) -> None:
        self._scene_manager.switch(scene(self._mxbiflow), defer=defer)

    def _mark_refresh(self) -> None:
        self._need_refresh = True

    def _set_current_animal(self, animal: str) -> None:
        self._session.set_current_animal(animal)
        self._need_refresh = True

    def _clear_current_animal(self) -> None:
        if self._session.current_animal is None:
            return

        # End a running trial while its animal is still set: the scene saves,
        # settles and publishes the trial in quit().
        scene = self._scene_manager.current
        if scene is not None and not isinstance(scene, IDLE) and scene.running:
            self._switch(self._scenes[IDLE.name()], defer=False)

        self._session.clear_current_animal()
        self._mark_refresh()

    def level_up(self) -> None:
        """Manually increase the current animal's current stage level."""
        if self._session.current_animal is None:
            return
        self._session.level_up()
        self._mark_refresh()

    def level_down(self) -> None:
        """Manually decrease the current animal's current stage level."""
        animal = self._session.current_animal
        if animal is None or animal.current_stage.level == 0:
            return
        self._session.level_down()
        self._mark_refresh()

    def next_stage(self) -> None:
        """Manually move the current animal to the next configured stage."""
        target = self._session.next_stage
        if target is None:
            return
        if target not in self._scenes:
            logger.debug("manual stage target not registered: %s", target)
            return
        self._session.go_next_stage()
        self._mark_refresh()

    def prev_stage(self) -> None:
        """Manually move the current animal to the previous configured stage."""
        target = self._session.prev_stage
        if target is None:
            return
        if target not in self._scenes:
            logger.debug("manual stage target not registered: %s", target)
            return
        self._session.go_prev_stage()
        self._mark_refresh()

    def switch_stage(self, stage: str) -> None:
        """Manually move the current animal to a registered stage."""
        if self._session.current_animal is None:
            return
        if stage not in self._scenes:
            logger.warning("manual stage target not registered: %s", stage)
            return
        self._session.set_current_stage(stage)
        self._mark_refresh()

    def _handle_fault_event(self) -> None:
        fallback = self._scene_manager.fault_fallback
        if isinstance(self._scene_manager.current, fallback):
            return

        self._switch(fallback)

    def _handle_unknown_animal(self, tag: str | None) -> None:
        # A failed read and a tag outside the configured animals alike: every animal at
        # the device gets a task. A later valid read moves to the real animal.
        fallback = self._session.config.unknown_animal_as
        rfid_logger.warning(
            "Animal without a configured RFID tag runs as the fallback animal",
            extra={"animal_id": tag, "fallback_animal": fallback},
        )
        if fallback:
            self._set_current_animal(fallback)

    def handle_event(self, event: Event) -> None:
        if event.type != EVT_DETECTOR:
            return

        msg: DetectorMsg = event.msg
        logger.debug(
            "detector event received: kind=%s, animal=%s", msg.kind, msg.animal
        )

        match msg.kind:
            case DetectorEvent.FAULT_DETECTED:
                self._pending_animal = None
                self._handle_fault_event()

            case DetectorEvent.ANIMAL_ENTERED:
                self._pending_animal = None
                if msg.animal is None:
                    return
                self._set_current_animal(msg.animal)

            case DetectorEvent.UNKNOWN_ANIMAL_ENTERED:
                self._pending_animal = None
                self._handle_unknown_animal(msg.animal)

            case DetectorEvent.ANIMAL_IDENTIFIED:
                self._pending_animal = msg.animal

            case DetectorEvent.ANIMAL_LEFT:
                self._pending_animal = None
                self._clear_current_animal()

    def _should_refresh(self) -> bool:
        current = self._scene_manager.current
        return (
            current is not None
            and not isinstance(current, IDLE)
            and not current.running
        )

    def update(self) -> None:
        self._apply_pending_identity()
        if self._should_refresh():
            self._mark_refresh()

        if not self._need_refresh:
            return

        self._need_refresh = False
        self._refresh_by_state()

    def _apply_pending_identity(self) -> None:
        animal = self._pending_animal
        if animal is None:
            return
        current = self._session.current_animal
        if current is not None and current.name == animal:
            self._pending_animal = None
            return
        scene = self._scene_manager.current
        if scene is not None and not isinstance(scene, IDLE) and scene.running:
            return
        self._pending_animal = None
        previous = current.name if current is not None else None
        self._set_current_animal(animal)
        rfid_logger.info(
            "Applied identified animal at trial boundary",
            extra={"previous_animal": previous, "animal": animal},
        )

    def _refresh_by_state(self) -> None:
        animal = self._session.current_animal

        if animal is None:
            if not isinstance(self._scene_manager.current, IDLE):
                self._switch(self._scenes[IDLE.name()])
            return

        stage = animal.current_stage.stage_name
        self._switch(self._scenes[stage])
