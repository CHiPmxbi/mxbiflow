"""``db.json`` follows the animals the rig sees in cogmote and CogMatrix."""

import json
import os
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch

from mxbiflow.cogsoma.config.local_database import update_local_database
from mxbiflow.core.path import get_database_path


class LocalDatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        home = patch.dict(os.environ, {"HOME": directory.name})
        home.start()
        self.addCleanup(home.stop)
        self.path: Path = get_database_path()
        self.path.parent.mkdir(parents=True)

    def write(self, animals: dict[str, str]) -> None:
        self.path.write_text(json.dumps({"experimenter": ["me"], "animals": animals}))

    def animals(self) -> dict[str, str]:
        return json.loads(self.path.read_text())["animals"]

    def test_a_missing_file_is_created(self) -> None:
        update_local_database(animals={"Mira": "t1"}, experimenter="Ada")

        self.assertEqual(
            json.loads(self.path.read_text()),
            {"experimenter": ["Ada"], "animals": {"t1": "Mira"}},
        )

    def test_others_stay_and_the_new_animal_wins_by_name_and_by_tag(self) -> None:
        self.write({"t1": "Mira", "t2": "Kiwi", "t3": "Test"})

        # Mira has a new tag, and Kiwi's old one is now on Oli.
        update_local_database(animals={"Mira": "t9", "Oli": "t2"})

        self.assertEqual(self.animals(), {"t3": "Test", "t9": "Mira", "t2": "Oli"})

    def test_nothing_new_leaves_the_file_untouched(self) -> None:
        self.write({"t1": "Mira"})
        before = self.path.read_bytes()

        update_local_database(animals={"Mira": "t1"}, experimenter="me")

        self.assertEqual(self.path.read_bytes(), before)

    def test_an_invalid_file_is_logged_and_kept(self) -> None:
        self.path.write_text("{")

        with self.assertLogs("mxbiflow", "ERROR"):
            update_local_database(animals={"Mira": "t1"})

        self.assertEqual(self.path.read_text(), "{")


if __name__ == "__main__":
    unittest.main()
