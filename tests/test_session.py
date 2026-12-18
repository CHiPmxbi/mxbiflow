import json
import unittest
from collections.abc import Generator, Mapping
from contextlib import contextmanager
from pathlib import Path
from tempfile import TemporaryDirectory
from typing import Any
from unittest.mock import patch
from uuid import UUID

from pydantic import BaseModel, ValidationError, computed_field
from sessions import session_of
from subjects import make_subject

from mxbiflow.models.animal import Animal, StageSnapshot, StageState
from mxbiflow.models.session import Session
from mxbiflow.models.session_config import SessionConfig
from mxbiflow.models.stage_config import StageConfig, StageDefinition, StageLevel
from mxbiflow.models.subject import Subject


class ExampleContext(BaseModel):
    value: int


@contextmanager
def recorded_snapshots() -> Generator[list[dict[str, Any]]]:
    """The snapshots a session writes meanwhile, in place of its file."""
    snapshots: list[dict[str, Any]] = []

    def record(path: Path, text: str) -> None:
        snapshots.append(json.loads(text))

    with patch("mxbiflow.models.session.atomic_write", record):
        yield snapshots


def make_session(
    *,
    stages: dict[str, dict[str, Any]] | None = None,
    id: UUID | None = None,
    definitions: Mapping[str, StageDefinition] | None = None,
    number: int = 1,
    data_root: Path = Path("unused"),
) -> Session:
    animal_config = make_subject(
        id=id,
        stages=stages or {},
        rfid_tag="rfid-1",
        name="animal-1",
        stage="vocalization_discriminate",
        level=2,
    )
    config = SessionConfig(
        experimenter="tester",
        unknown_animal_as=animal_config.name,
        subjects=(animal_config,),
    )
    return session_of(config, stages=definitions, number=number, data_root=data_root)


class SessionModelTests(unittest.TestCase):
    def test_a_subject_requires_one_rfid_tag(self) -> None:
        for data in ({"name": "a"}, {"name": "a", "rfid_tag": ""}):
            with self.assertRaisesRegex(ValidationError, "rfid_tag"):
                Subject.model_validate(data)

    def test_session_config_requires_a_configured_fallback_animal(self) -> None:
        animal = make_subject(rfid_tag="animal-1-tag", name="animal-1")

        self.assertIsNone(SessionConfig().unknown_animal_as)
        for name, message in [
            (None, "must be set"),
            ("animal-2", "'animal-2' is not one of the subjects: animal-1"),
        ]:
            with self.subTest(name=name), self.assertRaisesRegex(ValueError, message):
                SessionConfig(unknown_animal_as=name, subjects=(animal,))

    def test_subjects_are_told_apart(self) -> None:
        mira = make_subject("Mira", "t1", id=UUID(int=1))
        for other, message in (
            (make_subject("Mira", "t2", id=UUID(int=2)), "names must be unique.*Mira"),
            (
                make_subject("Kiwi", "t1", id=UUID(int=2)),
                "RFID tags must be unique.*t1",
            ),
            (
                make_subject("Kiwi", "t2", id=UUID(int=1)),
                "IDs must be unique.*00000000-0000-0000-0000-000000000001",
            ),
        ):
            with self.subTest(message), self.assertRaisesRegex(ValueError, message):
                SessionConfig(unknown_animal_as="Mira", subjects=(mira, other))
        # Without CogMatrix no subject has an ID.
        SessionConfig(
            unknown_animal_as="Mira",
            subjects=(make_subject("Mira", "t1"), make_subject("Kiwi", "t2")),
        )

    def test_the_animals_come_from_the_subjects(self) -> None:
        subject = make_subject(rfid_tag="rfid-1", name="animal-1", stage="s", level=2)
        config = SessionConfig(unknown_animal_as="animal-1", subjects=(subject,))

        animal = session_of(config).animals["animal-1"]

        self.assertIs(animal.subject, subject)
        self.assertEqual(animal.current_stage.stage_name, "s")
        self.assertEqual(animal.current_stage.initial_level, 2)
        self.assertEqual(animal.current_stage.level, 2)

    def test_only_session_exposes_state_mutation_methods(self) -> None:
        session = make_session()
        animal = session.animals["animal-1"]
        stage = animal.current_stage

        for method in (
            "start_animal_session",
            "end_animal_session",
            "set_current_stage",
            "add_trial",
            "level_up",
            "level_down",
            "set_context",
        ):
            self.assertFalse(hasattr(animal, method), method)

        for method in ("add_trial", "level_up", "level_down", "set_context"):
            self.assertFalse(hasattr(stage, method), method)

        self.assertTrue(callable(session.add_trial))
        self.assertTrue(callable(session.level_up))
        self.assertTrue(callable(session.set_stage_context))

    def test_properties_expose_config_and_state(self) -> None:
        session = make_session()
        animal = session.animals["animal-1"]

        self.assertEqual(session.config.experimenter, "tester")
        self.assertEqual(list(session.animals), ["animal-1"])
        self.assertIsNone(session.current_animal)
        with self.assertRaisesRegex(RuntimeError, "set_current_animal"):
            session.require_current_animal()

        session.set_current_animal("animal-1")
        self.assertIs(session.require_current_animal(), animal)
        self.assertEqual(animal.rfid_tag, animal.subject.rfid_tag)
        self.assertEqual(animal.name, animal.subject.name)
        self.assertNotIn("rfid_tag", Animal.model_fields)
        self.assertNotIn("name", Animal.model_fields)

        with self.assertRaises(ValidationError):
            session.config.experimenter = "changed"  # type: ignore[misc]
        with self.assertRaises(ValidationError):
            animal.subject = make_subject("other", "tag")  # type: ignore[misc]
        with self.assertRaises(ValidationError):
            animal.subject.name = "changed"  # type: ignore[misc]

    def test_snapshot_has_only_config_and_state_at_the_top_level(self) -> None:
        session = make_session()

        snapshot = session.snapshot()

        self.assertEqual(set(snapshot), {"config", "state"})
        state = snapshot["state"]
        assert isinstance(state, dict)
        animal = state["animals"]["animal-1"]
        config = snapshot["config"]
        assert isinstance(config, dict)
        self.assertEqual(config["unknown_animal_as"], "animal-1")
        self.assertNotIn("unknown_animal_fallback", config)
        self.assertNotIn("unknown_animal_fallback_animal", config)
        self.assertEqual(
            config["subjects"][0],
            {
                "id": None,
                "name": "animal-1",
                "rfid_tag": "rfid-1",
                "config": {
                    "stage": "vocalization_discriminate",
                    "level": 2,
                    "stages": {},
                },
            },
        )
        self.assertEqual(animal["rfid_tag"], "rfid-1")
        self.assertEqual(animal["name"], "animal-1")
        self.assertNotIn("config", animal)
        self.assertIn("stages", animal)
        self.assertNotIn("stages_by_name", animal)
        self.assertIsNone(animal["initial_stage"])
        self.assertIsNone(animal["final_stage"])
        self.assertIn("current_animal_session", animal)
        self.assertNotIn("current_animal_session_state", animal)
        self.assertIn("animal_sessions", animal)
        self.assertNotIn("current_stage", animal)
        self.assertNotIn("sessions", animal)

    def test_stage_snapshots_capture_animal_session_boundaries(self) -> None:
        session = make_session()
        animal = session.animals["animal-1"]
        stage = animal.current_stage
        stage.contexts["stage.before"] = ExampleContext(value=1)

        session.set_current_animal("animal-1")

        initial_stage = animal.initial_stage
        assert initial_stage is not None
        self.assertEqual(initial_stage.stage_name, stage.stage_name)
        self.assertEqual(initial_stage.stage_trial_id, 0)
        self.assertEqual(initial_stage.level, 2)
        self.assertEqual(
            initial_stage.get_context("stage.before", ExampleContext),
            ExampleContext(value=1),
        )
        with self.assertRaises(ValidationError):
            initial_stage.level = 3  # type: ignore[misc]

        context = stage.get_context("stage.before", ExampleContext)
        assert context is not None
        context.value = 2
        session.add_trial()
        session.level_up()
        session.clear_current_animal()

        self.assertIs(animal.initial_stage, initial_stage)
        self.assertEqual(initial_stage.level, 2)
        self.assertEqual(
            initial_stage.get_context("stage.before", ExampleContext),
            ExampleContext(value=1),
        )

        final_stage = animal.final_stage
        assert final_stage is not None
        self.assertEqual(final_stage.stage_trial_id, 1)
        self.assertEqual(final_stage.level, 3)
        self.assertEqual(
            final_stage.get_context("stage.before", ExampleContext),
            ExampleContext(value=2),
        )

        session.level_up(animal="animal-1", stage=stage.stage_name)
        self.assertEqual(final_stage.level, 3)

        session.set_current_animal("animal-1")
        self.assertIsNone(animal.final_stage)
        session.set_current_stage(
            StageState(stage_name="second", initial_level=5, level=5)
        )
        session.clear_current_animal()

        self.assertIs(animal.initial_stage, initial_stage)
        assert animal.final_stage is not None
        self.assertEqual(animal.final_stage.stage_name, "second")
        self.assertEqual(animal.final_stage.level, 5)

        snapshot = session.snapshot()
        snapshot_state = snapshot["state"]
        assert isinstance(snapshot_state, dict)
        snapshot_animal = snapshot_state["animals"]["animal-1"]
        self.assertEqual(snapshot_animal["initial_stage"]["level"], 2)
        self.assertEqual(snapshot_animal["final_stage"]["stage_name"], "second")

    def test_stage_snapshot_requires_complete_stage_data(self) -> None:
        with self.assertRaises(ValidationError):
            StageSnapshot(stage_name="stage")  # type: ignore[call-arg]

    def test_lifecycle_changes_are_checkpointed_without_contexts(self) -> None:
        with TemporaryDirectory() as directory, recorded_snapshots() as snapshots:
            session = make_session(data_root=Path(directory) / "data")

            session.start()
            session.set_current_scene("idle")
            session.set_current_animal("animal-1")
            session.add_trial()
            session.set_context("session.summary", ExampleContext(value=1))
            session.set_animal_context("animal.summary", ExampleContext(value=2))
            session.set_stage_context("stage.result", ExampleContext(value=3))
            session.level_up()
            session.clear_current_animal()
            session.end()

            # Setting a context does not write the snapshot.
            self.assertEqual(len(snapshots), 7)
            self.assertIsNone(session.current_animal)
            self.assertIsNotNone(session.end_at)

            animal = session.animals["animal-1"]
            self.assertEqual(animal.trial_id, 1)
            self.assertEqual(animal.current_stage.level, 3)
            self.assertEqual(animal.current_stage.level_trial_id, 0)
            self.assertEqual(len(animal.animal_sessions), 1)
            self.assertIsNotNone(animal.animal_sessions[0].end_at)

            self.assertEqual(
                session.get_context("session.summary", ExampleContext),
                ExampleContext(value=1),
            )
            self.assertEqual(
                animal.get_context("animal.summary", ExampleContext),
                ExampleContext(value=2),
            )
            self.assertEqual(
                animal.current_stage.get_context("stage.result", ExampleContext),
                ExampleContext(value=3),
            )

            state = snapshots[-1]["state"]
            assert isinstance(state, dict)
            animal_state = state["animals"]["animal-1"]
            self.assertNotIn("contexts", state)
            self.assertNotIn("contexts", animal_state)
            self.assertNotIn(
                "contexts", animal_state["stages"]["vocalization_discriminate"]
            )
            self.assertNotIn("contexts", animal_state["final_stage"])
            self.assertNotIn("contexts", animal_state["initial_stage"])

    def test_the_session_has_one_current_snapshot(self) -> None:
        with TemporaryDirectory() as directory:
            root = Path(directory) / "data"
            session = make_session(data_root=root)
            session.set_current_scene("idle")
            self.assertFalse(root.exists())
            session.start()
            snapshot = root / session.snapshot_path
            self.assertEqual(
                snapshot.resolve(),
                root.resolve() / str(session.data_path) / "session.json",
            )
            self.assertTrue(snapshot.is_file())

            session.set_current_animal("animal-1")
            session.add_trial()
            payload = json.loads(snapshot.read_text(encoding="utf-8"))
            self.assertEqual(set(payload), {"config", "state"})
            self.assertEqual(payload["state"]["current_animal_name"], "animal-1")
            self.assertEqual(payload["state"]["animals"]["animal-1"]["trial_id"], 1)

            session.end()
            payload = json.loads(snapshot.read_text(encoding="utf-8"))
            self.assertEqual(payload, json.loads(json.dumps(session.snapshot())))
            self.assertIsNotNone(payload["state"]["end_at"])
            self.assertEqual([p for p in root.rglob("session.json")], [snapshot])

    def test_invalid_context_access_and_state_transitions_fail_explicitly(self) -> None:
        session = make_session()

        with self.assertRaisesRegex(ValueError, "context key"):
            session.set_context("", ExampleContext(value=1))
        with self.assertRaisesRegex(RuntimeError, "set_current_animal"):
            session.add_trial()
        with self.assertRaisesRegex(ValueError, "not found"):
            session.set_current_animal("unknown")

    def test_failed_and_unchanged_mutations_do_not_checkpoint(self) -> None:
        with TemporaryDirectory() as directory, recorded_snapshots() as snapshots:
            session = make_session(data_root=Path(directory))
            session.start()
            session.set_current_scene("idle")
            count = len(snapshots)

            session.set_current_scene("idle")
            with self.assertRaisesRegex(RuntimeError, "set_current_animal"):
                session.add_trial()
            with self.assertRaisesRegex(ValueError, "not found"):
                session.set_stage_context(
                    "stage.result",
                    ExampleContext(value=1),
                    animal="unknown",
                )
            self.assertEqual(len(snapshots), count)

            session.set_current_animal("animal-1")
            stage = session.require_current_animal().current_stage
            stage.level = 0
            stage.level_trial_id = 4
            count = len(snapshots)

            with self.assertRaisesRegex(ValueError, "less than 0"):
                session.level_down()

            self.assertEqual(stage.level, 0)
            self.assertEqual(stage.level_trial_id, 4)
            self.assertEqual(len(snapshots), count)

    def test_departed_animal_can_still_be_settled_explicitly(self) -> None:
        session = make_session()
        session.set_current_animal("animal-1")
        session.clear_current_animal()

        session.set_stage_context(
            "stage.result",
            ExampleContext(value=4),
            animal="animal-1",
            stage="vocalization_discriminate",
        )
        level = session.level_up(
            animal="animal-1",
            stage="vocalization_discriminate",
        )

        self.assertEqual(level, 3)
        self.assertEqual(
            session.animals["animal-1"].current_stage.get_context(
                "stage.result",
                ExampleContext,
            ),
            ExampleContext(value=4),
        )

    def test_the_subjects_are_where_the_next_run_starts(self) -> None:
        subjects = (
            make_subject(
                "animal-1", "rfid-1", stage="stage_a", level=2, id=UUID(int=1)
            ),
            make_subject("animal-2", "rfid-2", stage="other", level=4),
        )
        config = SessionConfig(
            unknown_animal_as="animal-1",
            subjects=subjects,
            stage_order=("stage_a", "stage_b"),
        )
        session = session_of(config)
        session.set_current_animal("animal-1")
        session.go_next_stage()
        session.level_up()

        moved, unmoved = session.subjects()
        self.assertEqual(
            moved,
            make_subject(
                "animal-1", "rfid-1", stage="stage_b", level=1, id=UUID(int=1)
            ),
        )
        self.assertEqual(unmoved, subjects[1])
        self.assertEqual(session.config.subjects, subjects)

        restarted = session_of(
            config.model_copy(update={"subjects": session.subjects()})
        )

        animal = restarted.animals["animal-1"]
        self.assertEqual(animal.current_stage_name, "stage_b")
        self.assertEqual(animal.current_stage.level, 1)


class Level(StageLevel):
    target_size: float


class TouchConfig(StageConfig[Level]):
    reward_ms: int

    @computed_field
    @property
    def doubled(self) -> int:
        return self.reward_ms * 2


DEFAULT = {"reward_ms": 100, "levels": [{"id": 1, "target_size": 0.4}]}


class StageConfigTests(unittest.TestCase):
    def _session(self, stages: dict[str, dict[str, Any]] | None = None) -> Session:
        definition = StageDefinition(model=TouchConfig, default=lambda: DEFAULT)
        session = make_session(
            stages=stages,
            definitions={"vocalization_discriminate": definition, "touch": definition},
        )
        session.set_current_animal("animal-1")
        return session

    def test_set_stage_config_keeps_only_what_differs_from_the_default(self) -> None:
        session = self._session()
        config = TouchConfig.model_validate(DEFAULT)
        changed = config.model_copy(
            update={"levels": (Level(id=1, target_size=0.3),), "reward_ms": 100}
        )

        session.set_stage_config(changed)

        self.assertEqual(
            session.subjects()[0].config.stages,
            {"vocalization_discriminate": {"levels": [{"id": 1, "target_size": 0.3}]}},
        )
        self.assertEqual(
            session.stage_config_document("vocalization_discriminate"),
            {"animal-1": {"levels": [{"id": 1, "target_size": 0.3}]}},
        )
        # Back to the default: the animal follows the default again.
        session.set_stage_config(
            config, animal="animal-1", stage="vocalization_discriminate"
        )
        self.assertEqual(session.subjects()[0].config.stages, {})

    def test_a_configuration_the_next_run_would_refuse_is_refused(self) -> None:
        session = self._session()
        config = TouchConfig.model_validate(DEFAULT)

        with self.assertRaises(ValidationError):
            session.set_stage_config(config.model_copy(update={"reward_ms": "long"}))
        session.set_stage_config(config.model_copy(update={"reward_ms": 5}))

        (subject,) = session.subjects()
        # `doubled` is computed, not a field of the configuration.
        self.assertEqual(
            subject.config.stages, {"vocalization_discriminate": {"reward_ms": 5}}
        )

    def test_a_stage_entered_by_name_starts_at_its_first_level(self) -> None:
        session = self._session()
        session.set_current_stage("touch")
        self.assertEqual(session.subjects()[0].config.level, 1)
        session.set_current_stage("idle")
        self.assertEqual(session.subjects()[0].config.level, 0)

    def test_the_animals_own_defaults_start_from_its_config(self) -> None:
        own = {"vocalization_discriminate": {"reward_ms": 9}}
        session = self._session(stages=own)

        (subject,) = session.subjects()
        self.assertEqual(subject.config.stages, own)
        self.assertEqual(subject.config.stage, "vocalization_discriminate")
        self.assertEqual(subject.config.level, 2)

    def test_set_stage_config_takes_only_the_stages_model(self) -> None:
        session = self._session()
        with self.assertRaises(TypeError):
            session.set_stage_config(Level(id=1, target_size=0.1))
        with self.assertRaisesRegex(ValueError, "no configuration model"):
            session.set_stage_config(TouchConfig.model_validate(DEFAULT), stage="other")


class StageNavigationTests(unittest.TestCase):
    @staticmethod
    def _make_session(
        *,
        stage: str = "stage_a",
        stage_order: tuple[str, ...] = (),
    ) -> tuple[Session, Animal]:
        animal_config = make_subject(
            rfid_tag="tag",
            name="animal-1",
            stage=stage,
        )
        session = session_of(
            SessionConfig(
                unknown_animal_as=animal_config.name,
                subjects=(animal_config,),
                stage_order=stage_order,
            )
        )
        animal = session.animals[animal_config.name]
        return session, animal

    def test_adjacent_stages_are_none_without_current_animal(self) -> None:
        session, _animal = self._make_session(
            stage_order=("stage_a", "stage_b"),
        )

        self.assertIsNone(session.next_stage)
        self.assertIsNone(session.prev_stage)
        self.assertIsNone(session.go_next_stage())
        self.assertIsNone(session.go_prev_stage())

    def test_adjacent_stages_are_none_when_stage_order_is_empty(self) -> None:
        session, animal = self._make_session()
        session.set_current_animal("animal-1")

        self.assertIsNone(session.next_stage)
        self.assertIsNone(session.prev_stage)
        self.assertIsNone(session.go_next_stage())
        self.assertIsNone(session.go_prev_stage())
        self.assertEqual(animal.current_stage_name, "stage_a")

    def test_adjacent_stages_are_none_when_current_stage_not_in_order(self) -> None:
        session, animal = self._make_session(
            stage="other",
            stage_order=("stage_a", "stage_b"),
        )
        session.set_current_animal("animal-1")

        self.assertIsNone(session.next_stage)
        self.assertIsNone(session.prev_stage)
        self.assertIsNone(session.go_next_stage())
        self.assertIsNone(session.go_prev_stage())
        self.assertEqual(animal.current_stage_name, "other")

    def test_adjacent_stages_clamp_at_ends(self) -> None:
        first_session, first_animal = self._make_session(
            stage="stage_a",
            stage_order=("stage_a", "stage_b", "stage_c"),
        )
        first_session.set_current_animal("animal-1")

        self.assertEqual(first_session.next_stage, "stage_b")
        self.assertIsNone(first_session.prev_stage)
        self.assertIsNone(first_session.go_prev_stage())
        self.assertEqual(first_animal.current_stage_name, "stage_a")

        last_session, last_animal = self._make_session(
            stage="stage_c",
            stage_order=("stage_a", "stage_b", "stage_c"),
        )
        last_session.set_current_animal("animal-1")

        self.assertEqual(last_session.prev_stage, "stage_b")
        self.assertIsNone(last_session.next_stage)
        self.assertIsNone(last_session.go_next_stage())
        self.assertEqual(last_animal.current_stage_name, "stage_c")

    def test_go_next_stage_moves_to_next_configured_stage(self) -> None:
        session, animal = self._make_session(
            stage="stage_a",
            stage_order=("stage_a", "stage_b", "stage_c"),
        )
        session.set_current_animal("animal-1")

        self.assertEqual(session.next_stage, "stage_b")
        result = session.go_next_stage()

        self.assertEqual(result, "stage_b")
        self.assertEqual(animal.current_stage_name, "stage_b")
        self.assertIn("stage_b", animal.stages)

    def test_go_prev_stage_moves_to_previous_configured_stage(self) -> None:
        session, animal = self._make_session(
            stage="stage_b",
            stage_order=("stage_a", "stage_b", "stage_c"),
        )
        session.set_current_animal("animal-1")

        self.assertEqual(session.prev_stage, "stage_a")
        result = session.go_prev_stage()

        self.assertEqual(result, "stage_a")
        self.assertEqual(animal.current_stage_name, "stage_a")
        self.assertIn("stage_a", animal.stages)


if __name__ == "__main__":
    unittest.main()
