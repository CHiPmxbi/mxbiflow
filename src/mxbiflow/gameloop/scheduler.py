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

    def refresh(self) -> None:
        """Create the current animal's scene again, for its stage and level now."""
        self._need_refresh = True

    def end_trial(self) -> None:
        """End the running trial now, if there is one.

        The scene saves, settles and publishes the trial in ``quit()``, with the animal
        and the stage the session has then: call it before changing either.
        """
        scene = self._scene_manager.current
        if scene is not None and not isinstance(scene, IDLE) and scene.running:
            self._switch(self._scenes[IDLE.name()], defer=False)

    def _set_current_animal(self, animal: str) -> None:
        self.end_trial()
        self._session.set_current_animal(animal)
        self._need_refresh = True

    def _clear_current_animal(self) -> None:
        if self._session.current_animal is None:
            return

        self.end_trial()
        self._session.clear_current_animal()
        self.refresh()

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
            self.refresh()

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
