import unittest
from unittest.mock import Mock, patch

from pygame import Event, Surface
from scenes import HeadlessIdle
from sessions import session_of
from subjects import make_subject

from mxbiflow.core.context import MXBIFlow
from mxbiflow.driver import MXBI
from mxbiflow.driver.detector.detector import DetectorEvent
from mxbiflow.gameloop.detector_bridge import EVT_DETECTOR, DetectorMsg
from mxbiflow.gameloop.scheduler import Scheduler
from mxbiflow.models.session_config import SessionConfig
from mxbiflow.scene import SceneManager
from mxbiflow.scene.scene import Scene


class TargetStage(Scene):
    def start(self) -> None:
        self._running = True

    def quit(self) -> None:
        self._running = False

    def handle_event(self, event: Event) -> None:
        pass

    def update(self, dt_s: float) -> None:
        pass

    def draw(self, screen: Surface) -> None:
        pass


class StageA(Scene):
    def start(self) -> None:
        self._running = True

    def quit(self) -> None:
        self._running = False

    def handle_event(self, event: Event) -> None:
        pass

    def update(self, dt_s: float) -> None:
        pass

    def draw(self, screen: Surface) -> None:
        pass


class StageB(StageA):
    pass


class StageC(StageA):
    pass


class UnknownAnimalTests(unittest.TestCase):
    def setUp(self) -> None:
        configs = (
            make_subject(rfid_tag="fallback-tag", name="fallback", stage="stage_a"),
            make_subject(rfid_tag="identified-tag", name="identified", stage="stage_b"),
        )
        self.session = session_of(
            SessionConfig(unknown_animal_as="fallback", subjects=configs)
        )
        self.manager = SceneManager()
        self.manager.register([StageA, StageB])
        self.manager.register({"idle": HeadlessIdle})
        self.scheduler = Scheduler(
            MXBIFlow(self.session, Mock(spec=MXBI)), self.manager
        )

    def send(self, kind: DetectorEvent, animal: str | None = None) -> None:
        self.scheduler.handle_event(
            Event(EVT_DETECTOR, msg=DetectorMsg(kind=kind, animal=animal))
        )
        self.scheduler.update()
        self.manager.apply_pending()

    def test_starts_the_fallback_task_and_a_later_read_moves_to_the_real_animal(
        self,
    ) -> None:
        for name, tag in [("missed read", None), ("tag outside", "other-tag")]:
            with self.subTest(name):
                self.send(DetectorEvent.UNKNOWN_ANIMAL_ENTERED, tag)
                fallback = self.session.require_current_animal()
                self.assertEqual(fallback.name, "fallback")
                self.assertIsInstance(self.manager.current, StageA)

                # The running trial stays the fallback animal's.
                self.send(DetectorEvent.ANIMAL_IDENTIFIED, "identified")
                self.assertEqual(self.session.require_current_animal().name, "fallback")
                self.session.add_trial()
                trials = fallback.trial_id
                assert self.manager.current is not None
                self.manager.current.quit()
                self.scheduler.update()
                self.manager.apply_pending()

                self.assertEqual(
                    self.session.require_current_animal().name, "identified"
                )
                self.assertIsInstance(self.manager.current, StageB)
                self.assertEqual(fallback.trial_id, trials)
                self.send(DetectorEvent.ANIMAL_LEFT)

    def test_a_session_without_animals_stays_idle(self) -> None:
        session = session_of(SessionConfig())
        manager = SceneManager()
        manager.register({"idle": HeadlessIdle})
        scheduler = Scheduler(MXBIFlow(session, Mock(spec=MXBI)), manager)

        scheduler.handle_event(
            Event(
                EVT_DETECTOR,
                msg=DetectorMsg(
                    kind=DetectorEvent.UNKNOWN_ANIMAL_ENTERED, animal="tag"
                ),
            )
        )
        scheduler.update()

        self.assertIsNone(session.current_animal)


class IdentityUpdateTests(unittest.TestCase):
    def setUp(self) -> None:
        configs = (
            make_subject(rfid_tag="fallback-tag", name="fallback", stage="stage_a"),
            make_subject(rfid_tag="identified-tag", name="identified", stage="stage_b"),
        )
        self.session = session_of(
            SessionConfig(unknown_animal_as="fallback", subjects=configs)
        )
        self.manager = SceneManager()
        self.manager.register([StageA, StageB, StageC])
        self.manager.register({"idle": StageC})
        self.manager.fault_fallback = "stage_c"
        self.scheduler = Scheduler(
            MXBIFlow(self.session, Mock(spec=MXBI)), self.manager
        )
        self.send(DetectorEvent.ANIMAL_ENTERED, "fallback")
        self.scheduler.update()
        self.manager.apply_pending()

    def send(self, kind: DetectorEvent, animal: str | None = None) -> None:
        self.scheduler.handle_event(
            Event(
                EVT_DETECTOR,
                msg=DetectorMsg(kind=kind, animal=animal),
            )
        )

    def test_waits_for_trial_end_and_preserves_previous_trial_ownership(self) -> None:
        fallback = self.session.require_current_animal()
        previous_session = fallback.current_animal_session
        assert previous_session is not None
        self.send(DetectorEvent.ANIMAL_IDENTIFIED, "identified")
        self.scheduler.update()
        self.manager.apply_pending()
        self.assertEqual(self.session.require_current_animal().name, "fallback")
        self.assertIsInstance(self.manager.current, StageA)
        self.session.add_trial()
        assert self.manager.current is not None
        self.manager.current.quit()
        self.scheduler.update()
        self.manager.apply_pending()
        self.assertEqual(self.session.require_current_animal().name, "identified")
        self.assertIsInstance(self.manager.current, StageB)
        self.assertEqual(fallback.trial_id, 1)
        self.assertIsNotNone(previous_session.end_at)
        self.assertEqual(previous_session.trial_id, 1)
        self.assertEqual(self.session.require_current_animal().trial_id, 0)

    def test_same_fallback_identity_does_not_restart_session_or_scene(self) -> None:
        animal = self.session.require_current_animal()
        previous_session = animal.current_animal_session
        scene = self.manager.current
        self.send(DetectorEvent.ANIMAL_IDENTIFIED, "fallback")
        self.scheduler.update()
        self.manager.apply_pending()
        self.assertIs(animal.current_animal_session, previous_session)
        self.assertIs(self.manager.current, scene)

    def test_applies_identity_when_no_trial_is_running(self) -> None:
        self.manager.current = None
        self.send(DetectorEvent.ANIMAL_IDENTIFIED, "identified")
        self.scheduler.update()
        self.manager.apply_pending()
        self.assertEqual(self.session.require_current_animal().name, "identified")
        self.assertIsInstance(self.manager.current, StageB)

    def test_leave_ends_the_running_trial_while_its_animal_is_set(self) -> None:
        seen: list[str | None] = []
        scene = self.manager.current
        assert scene is not None
        original_quit = scene.quit

        def quit_and_record() -> None:
            current = self.session.current_animal
            seen.append(current.name if current is not None else None)
            original_quit()

        scene.quit = quit_and_record  # type: ignore[method-assign]
        self.send(DetectorEvent.ANIMAL_LEFT)
        self.scheduler.update()
        self.manager.apply_pending()

        self.assertEqual(seen, ["fallback"])
        self.assertIsNone(self.session.current_animal)
        self.assertIsInstance(self.manager.current, StageC)

    def test_another_animal_ends_the_running_trial_while_its_animal_is_set(
        self,
    ) -> None:
        scene = self.manager.current
        assert scene is not None
        seen: list[str] = []
        with patch.object(
            scene,
            "quit",
            lambda: seen.append(self.session.require_current_animal().name),
        ):
            self.send(DetectorEvent.ANIMAL_ENTERED, "identified")
            self.scheduler.update()
            self.manager.apply_pending()

        self.assertEqual(seen, ["fallback"])
        self.assertIsInstance(self.manager.current, StageB)

    def test_leave_cancels_pending_identity(self) -> None:
        self.send(DetectorEvent.ANIMAL_IDENTIFIED, "identified")
        self.send(DetectorEvent.ANIMAL_LEFT)
        self.scheduler.update()
        self.manager.apply_pending()
        self.assertIsNone(self.session.current_animal)
        self.assertEqual(
            len(self.session.state.animals["identified"].animal_sessions), 0
        )

    def test_new_entry_cancels_pending_identity(self) -> None:
        self.send(DetectorEvent.ANIMAL_IDENTIFIED, "identified")
        self.send(DetectorEvent.UNKNOWN_ANIMAL_ENTERED)
        assert self.manager.current is not None
        self.manager.current.quit()
        self.scheduler.update()
        self.manager.apply_pending()
        self.assertEqual(self.session.require_current_animal().name, "fallback")

    def test_fault_cancels_pending_identity(self) -> None:
        self.send(DetectorEvent.ANIMAL_IDENTIFIED, "identified")
        self.send(DetectorEvent.FAULT_DETECTED)
        self.manager.apply_pending()
        assert self.manager.current is not None
        self.manager.current.quit()
        self.scheduler.update()
        self.manager.apply_pending()
        self.assertEqual(self.session.require_current_animal().name, "fallback")


if __name__ == "__main__":
    unittest.main()
