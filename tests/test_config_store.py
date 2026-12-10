import tempfile
import unittest
from pathlib import Path

from pydantic import BaseModel

from mxbiflow.core.config_store import ConfigStore, InvalidConfigError


class Settings(BaseModel):
    count: int = 1


class ConfigStoreTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "settings.json"

    def test_a_missing_file_starts_from_the_defaults(self) -> None:
        self.assertEqual(ConfigStore(self.path, Settings).value, Settings())
        self.assertFalse(self.path.exists())

    def test_an_invalid_file_is_an_error_and_kept(self) -> None:
        for text in ("{", '{"count": "many"}'):
            self.path.write_text(text, encoding="utf-8")
            with self.assertRaisesRegex(InvalidConfigError, "settings.json"):
                ConfigStore(self.path, Settings)
            self.assertEqual(self.path.read_text(encoding="utf-8"), text)

    def test_a_valid_file_is_read(self) -> None:
        self.path.write_text('{"count": 3}', encoding="utf-8")
        self.assertEqual(ConfigStore(self.path, Settings).value.count, 3)


if __name__ == "__main__":
    unittest.main()
