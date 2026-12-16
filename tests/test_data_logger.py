import unittest
from datetime import UTC, datetime
from pathlib import Path
from tempfile import TemporaryDirectory

from subjects import make_subject

from mxbiflow.driver import MXBIModel
from mxbiflow.errors import RunRefused
from mxbiflow.infra.data_logger import RESULT, DataFile, DataLogger
from mxbiflow.models.animal import Animal, StageState
from mxbiflow.models.session import (
    RuntimeStateStore,
    Session,
    SessionConfig,
    SessionState,
)


def make_session(*, session_id: int = 7) -> Session:
    animal_config = make_subject(
        rfid_tag="rfid-1",
        name="animal-1",
        stage="stage-1",
    )
    stage = StageState(stage_name="stage-1")
    return Session(
        config=SessionConfig(
            unknown_animal_as=animal_config.name,
            subjects=(animal_config,),
        ),
        mxbi_config=MXBIModel(),
        state=SessionState(
            session_id=session_id,
            animals={
                animal_config.name: Animal(
                    subject=animal_config,
                    current_stage_name=stage.stage_name,
                    stages={stage.stage_name: stage},
                )
            },
        ),
    )


class SessionDataPathTests(unittest.TestCase):
    def test_start_sets_relative_session_data_path(self) -> None:
        with TemporaryDirectory() as directory:
            data_root = Path(directory) / "data"
            session = make_session(session_id=0)
            session.set_session_store(
                RuntimeStateStore(Path(directory) / "state" / "runtime.json")
            )

            session.start(data_root)

            assert session.start_at is not None
            self.assertEqual(session.session_id, 1)
            self.assertEqual(
                session.data_path,
                Path(session.start_at.strftime("%Y%m%d")) / str(session.session_id),
            )
            assert session.data_path is not None
            self.assertFalse(session.data_path.is_absolute())
            self.assertEqual(
                session.absolute_data_path,
                data_root.resolve() / session.data_path,
            )

    def test_a_number_that_has_data_is_refused(self) -> None:
        """After a lost counter, the day's first run would be appended to."""
        with TemporaryDirectory() as directory:
            root = Path(directory) / "data"
            counter = Path(directory) / "runtime.json"

            def start() -> Session:
                session = make_session(session_id=0)
                session.set_session_store(RuntimeStateStore(counter))
                session.start(root)
                session.set_current_animal("animal-1")
                return session

            first = start()
            counter.unlink()

            with self.assertRaisesRegex(RunRefused, "already has data"):
                start()
            self.assertEqual((first.session_id, start().session_id), (1, 2))

    def test_the_runs_own_directory_counts_as_data(self) -> None:
        with TemporaryDirectory() as directory:
            session = make_session()
            now = datetime.now(UTC).strftime("%Y%m%d")
            (Path(directory) / now / "7").mkdir(parents=True)

            with self.assertRaisesRegex(RunRefused, "already has data"):
                session.start(Path(directory))

            self.assertIsNone(session.start_at)

    def test_json_dump_contains_session_data_path_as_string(self) -> None:
        with TemporaryDirectory() as directory:
            session = make_session()
            session.start(Path(directory) / "data")

            payload = session.snapshot()

            assert session.data_path is not None
            state = payload["state"]
            assert isinstance(state, dict)
            self.assertEqual(state["data_path"], str(session.data_path))

    def test_derived_paths_keep_the_path_created_at_session_start(self) -> None:
        with TemporaryDirectory() as directory:
            session = make_session()
            session.start(Path(directory) / "data")
            animal_path = session.animal_data_path("animal-1")
            screenshot_path = session.screenshot_data_path

            session.state.session_id += 1

            self.assertEqual(session.animal_data_path("animal-1"), animal_path)
            self.assertEqual(session.screenshot_data_path, screenshot_path)


class DataLoggerTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name) / "data"
        self.session = make_session()

    def logger(self, file: DataFile = RESULT) -> DataLogger:
        return DataLogger(self.session, animal="animal-1", stage="stage-1", file=file)

    def test_records_are_appended_to_the_stages_file(self) -> None:
        self.session.start(self.root)
        logger = self.logger()

        logger.save({"trial_id": 1, "note": "über"})
        logger.save({"trial_id": 2})

        self.assertEqual(
            logger.path,
            self.session.absolute_animal_data_path("animal-1")
            / "stage-1"
            / "result.jsonl",
        )
        self.assertEqual(
            logger.path.read_text(encoding="utf-8"),
            '{"trial_id": 1, "note": "über"}\n{"trial_id": 2}\n',
        )

    def test_the_directory_appears_with_the_first_record(self) -> None:
        self.session.start(self.root)
        logger = self.logger()

        self.assertFalse(logger.path.parent.exists())
        logger.save({"trial_id": 1})
        self.assertTrue(logger.path.parent.is_dir())

    def test_a_record_that_is_not_json_leaves_no_file(self) -> None:
        self.session.start(self.root)
        logger = self.logger()

        with self.assertRaises(TypeError):
            logger.save({"invalid": object()})

        self.assertFalse(logger.path.exists())

    def test_a_session_not_started_is_refused(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "not started"):
            self.logger()


if __name__ == "__main__":
    unittest.main()
