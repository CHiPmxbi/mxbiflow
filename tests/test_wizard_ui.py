import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import UUID

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog
from subjects import make_subject

from mxbiflow.core.configuration import Configuration
from mxbiflow.core.path import get_database_path, get_run_config_path, set_base_path
from mxbiflow.driver import MXBIModel
from mxbiflow.models.database import MXBIDatabase
from mxbiflow.models.levels import Levels
from mxbiflow.models.session_config import SessionConfig
from mxbiflow.scene import SceneManager
from mxbiflow.ui.application import require_application
from mxbiflow.ui.experiment_panel import ExperimentPanel
from mxbiflow.ui.wizard import run_wizard


class ApplicationTests(unittest.TestCase):
    application: QApplication

    @classmethod
    def setUpClass(cls) -> None:
        application = QApplication.instance()
        cls.application = (
            application if isinstance(application, QApplication) else QApplication([])
        )

    def test_existing_application_is_reused_and_kept_running(self) -> None:
        self.application.setQuitOnLastWindowClosed(True)

        result = require_application()

        self.assertIs(result, self.application)
        self.assertFalse(result.quitOnLastWindowClosed())


class WizardTests(unittest.TestCase):
    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        set_base_path(Path(self.directory.name))

    @patch("mxbiflow.ui.wizard.ExperimentPanel")
    @patch("mxbiflow.ui.wizard.MXBIPanel")
    @patch("mxbiflow.ui.wizard.require_application")
    def test_first_panel_rejection_stops_the_wizard(
        self,
        require_application: Mock,
        mxbi_panel_class: Mock,
        experiment_panel_class: Mock,
    ) -> None:
        mxbi_panel_class.return_value.exec.return_value = QDialog.DialogCode.Rejected

        self.assertFalse(run_wizard(Mock()))

        require_application.assert_called_once_with()
        experiment_panel_class.assert_not_called()

    @patch("mxbiflow.ui.wizard.ExperimentPanel")
    @patch("mxbiflow.ui.wizard.MXBIPanel")
    @patch("mxbiflow.ui.wizard.require_application")
    def test_second_panel_rejection_returns_false(
        self,
        _require_application: Mock,
        mxbi_panel_class: Mock,
        experiment_panel_class: Mock,
    ) -> None:
        mxbi_panel_class.return_value.exec.return_value = QDialog.DialogCode.Accepted
        experiment_panel_class.return_value.exec.return_value = (
            QDialog.DialogCode.Rejected
        )

        self.assertFalse(run_wizard(Mock()))

    @patch("mxbiflow.ui.wizard.ExperimentPanel")
    @patch("mxbiflow.ui.wizard.MXBIPanel")
    @patch("mxbiflow.ui.wizard.require_application")
    def test_accepted_panels_run_in_order(
        self,
        _require_application: Mock,
        mxbi_panel_class: Mock,
        experiment_panel_class: Mock,
    ) -> None:
        events: list[str] = []
        mxbi_panel_class.return_value.exec.side_effect = lambda: (
            events.append("mxbi") or QDialog.DialogCode.Accepted
        )
        experiment_panel_class.return_value.exec.side_effect = lambda: (
            events.append("experiment") or QDialog.DialogCode.Accepted
        )

        self.assertTrue(run_wizard(Mock()))
        self.assertEqual(events, ["mxbi", "experiment"])

    def test_application_is_created_and_kept_available(self) -> None:
        code = """
import os
import gc
os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
from PySide6.QtWidgets import QApplication
from mxbiflow.ui.application import require_application

application = require_application()
assert QApplication.instance() is application
assert not application.quitOnLastWindowClosed()
del application
gc.collect()
assert isinstance(QApplication.instance(), QApplication)
"""
        result = subprocess.run(
            [sys.executable, "-c", code],
            capture_output=True,
            check=False,
            text=True,
        )

        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()


class AnimalCardTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if QApplication.instance() is None:
            QApplication([])

    def test_saving_keeps_the_animals_own_defaults(self) -> None:
        from mxbiflow.ui.components.animal import AnimalCard, AnimalOption

        card = AnimalCard(
            None,
            [AnimalOption("Mira", "t1"), AnimalOption("Kiwi", "t2")],
            {"detect": {"default": [1, 2]}},
        )
        config = make_subject(
            rfid_tag="t1",
            name="Mira",
            stage="detect",
            level=2,
            stages={"detect": {"reward_ms": 5}},
        )

        card.load_config(config)

        self.assertEqual(card.result, config)

        # Another animal does not take them over.
        card.combo_animal_name.setCurrentText("Kiwi")
        assert card.result is not None
        self.assertEqual(card.result.config.stages, {})

    def test_a_level_outside_the_table_is_kept(self) -> None:
        from mxbiflow.ui.components.animal import AnimalCard, AnimalOption

        card = AnimalCard(
            None, [AnimalOption("Mira", "t1")], {"detect": {"default": [1, 2]}}
        )
        config = make_subject("Mira", "t1", stage="detect", level=5)

        card.load_config(config)

        self.assertEqual(card.result, config)

    def test_a_stage_without_levels_saves_no_progress(self) -> None:
        from mxbiflow.ui.components.animal import AnimalCard, AnimalOption

        card = AnimalCard(
            None,
            [AnimalOption("Mira", "t1")],
            {"detect": {"default": [1, 2]}, "hold": {"default": []}},
        )
        card.load_config(make_subject("Mira", "t1", stage="detect", level=2))

        card.combo_stage.setCurrentText("hold")
        assert card.result is not None
        self.assertIsNone(card.result.config.progress)

        card.combo_stage.setCurrentText("detect")
        assert card.result is not None
        self.assertEqual(card.result.config.progress, Levels(level=1))


class LocalExperimentPanelTests(unittest.TestCase):
    """The experiment panel on the experiment's own ``config/run.json``."""

    @classmethod
    def setUpClass(cls) -> None:
        if QApplication.instance() is None:
            QApplication([])

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        home = patch.dict(os.environ, {"HOME": directory.name})
        home.start()
        self.addCleanup(home.stop)
        set_base_path(Path(directory.name))

    def open_panel(
        self, session: SessionConfig, animals: dict[str, str]
    ) -> ExperimentPanel:
        from mxbiflow.core.hardware import save_hardware

        save_hardware(MXBIModel(), None)
        Configuration(session=session, hardware=MXBIModel()).write(
            get_run_config_path()
        )
        get_database_path().parent.mkdir(parents=True, exist_ok=True)
        get_database_path().write_text(
            MXBIDatabase(experimenter=["auto"], animals=animals).model_dump_json()
        )
        return ExperimentPanel(SceneManager())

    def test_saving_keeps_a_subject_with_its_id_and_the_runs_levels(self) -> None:
        session = SessionConfig(
            subjects=(make_subject("Mira", "t1", level=2, id=UUID(int=1)),),
            unknown_animal_as="Mira",
            stage_configs={"idle": {"levels": [{"id": 1}, {"id": 2}, {"id": 3}]}},
        )
        panel = self.open_panel(session, {"t1": "Mira"})

        panel.button_continue.click()

        self.assertEqual(panel.label_error.text(), "")
        saved = Configuration.read(get_run_config_path()).session
        self.assertEqual(saved.subjects, session.subjects)

    def test_the_frame_rate_is_shown_and_saved(self) -> None:
        panel = self.open_panel(SessionConfig(max_fps=45), {})
        field = panel.group_config.spin_max_fps
        self.assertEqual(field.value(), 45)

        field.setValue(60)
        panel.button_continue.click()

        saved = Configuration.read(get_run_config_path()).session
        self.assertEqual(saved.max_fps, 60)

    def test_without_subjects_there_is_no_fallback_animal(self) -> None:
        panel = self.open_panel(SessionConfig(), {"t1": "Mira"})

        panel.button_continue.click()

        saved = Configuration.read(get_run_config_path()).session
        self.assertEqual((saved.subjects, saved.unknown_animal_as), ((), None))

    def test_an_unknown_stage_blocks_the_panel(self) -> None:
        panel = self.open_panel(SessionConfig(default_scene="gone"), {})

        self.assertIn("unknown stages gone", panel.label_error.text())
        self.assertFalse(panel.button_continue.isEnabled())
