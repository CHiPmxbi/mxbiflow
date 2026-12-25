import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtCore import Qt
from PySide6.QtTest import QTest
from PySide6.QtWidgets import QApplication

from mxbiflow.core.configuration import Configuration
from mxbiflow.core.path import get_run_config_path, set_base_path
from mxbiflow.driver import MXBIModel
from mxbiflow.driver.screen import get_screen_size
from mxbiflow.models.database import MXBIDatabase
from mxbiflow.models.session_config import SessionConfig
from mxbiflow.ui.mxbi_panel import MXBIPanel


class BaseConfigTests(unittest.TestCase):
    application: QApplication

    @classmethod
    def setUpClass(cls) -> None:
        application = QApplication.instance()
        cls.application = (
            application if isinstance(application, QApplication) else QApplication([])
        )

    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory()
        self._home_patch = patch.dict(
            os.environ, {"HOME": self._temporary_directory.name}
        )
        self._home_patch.start()
        set_base_path(Path(self._temporary_directory.name))

    def tearDown(self) -> None:
        self.application.processEvents()
        self._home_patch.stop()
        self._temporary_directory.cleanup()

    def test_panel_edits_the_experiment_config(self) -> None:
        path = get_run_config_path()
        # One the panel offers; which ones depends on the machine.
        screen = get_screen_size()[-1]
        size = (screen.width, screen.height)
        from mxbiflow.core.hardware import save_hardware

        save_hardware(MXBIModel(screen_size=size), None)
        Configuration(
            session=SessionConfig(note="kept"),
            hardware=MXBIModel(screen_size=size),
        ).write(path)

        panel = MXBIPanel()
        QTest.mouseClick(panel.save_button, Qt.MouseButton.LeftButton)

        saved = Configuration.read(path)
        self.assertEqual(saved.hardware.screen_size, size)
        self.assertEqual(saved.session.note, "kept")
        panel.close()

    def test_only_hardware_is_written_on_continue(self) -> None:
        # Regression: on a fresh machine without config/run.json, the
        # wizard must be able to generate a default config instead of
        # crashing on required fields.
        panel = MXBIPanel()
        config_path = get_run_config_path()
        self.assertFalse(config_path.exists())
        panel.continue_button.click()
        from mxbiflow.core.hardware import read_hardware

        read_hardware()
        self.assertFalse(config_path.exists())
        panel.close()

    def test_legacy_database_options_are_ignored(self) -> None:
        database = MXBIDatabase.model_validate(
            {
                "mxbis": ["mxbi1"],
                "experimenter": ["tester"],
                "animals": {"abcd": "mouse"},
            }
        )

        exported = database.model_dump()
        self.assertNotIn("mxbis", exported)
        self.assertEqual(exported["animals"], {"abcd": "mouse"})
        self.assertEqual(exported["experimenter"], ["tester"])


if __name__ == "__main__":
    unittest.main()
