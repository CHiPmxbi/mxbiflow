import unittest
from pathlib import Path
from tempfile import TemporaryDirectory

from mxbiflow.errors import RunRefused
from mxbiflow.models.session_counter import (
    RuntimeState,
    SessionCounter,
    SessionRuntimeState,
)


class SessionCounterTests(unittest.TestCase):
    def test_session_ids_persist_in_one_file(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "state" / "runtime.json"
            counter = SessionCounter(path)

            self.assertEqual(counter.next(), 1)
            self.assertEqual(counter.next(), 2)

            state = RuntimeState.model_validate_json(path.read_text(encoding="utf-8"))
            self.assertEqual(state.session.last_session_id, 2)

    def test_session_counter_resets_on_a_new_day(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "runtime.json"
            path.write_text(
                RuntimeState(
                    session=SessionRuntimeState(
                        day="2000-01-01",
                        last_session_id=9,
                    ),
                ).model_dump_json(),
                encoding="utf-8",
            )

            counter = SessionCounter(path)

            self.assertEqual(counter.next(), 1)

    def test_an_unreadable_file_is_refused_and_kept(self) -> None:
        with TemporaryDirectory() as directory:
            path = Path(directory) / "runtime.json"
            path.write_text("invalid", encoding="utf-8")

            with self.assertRaisesRegex(RunRefused, "repair or delete it"):
                SessionCounter(path).next()

            self.assertEqual(path.read_text(encoding="utf-8"), "invalid")


if __name__ == "__main__":
    unittest.main()
