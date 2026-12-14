import os
import subprocess
import sys
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog

from mxbiflow.core.path import set_base_path
from mxbiflow.ui.application import require_application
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
        source = patch("mxbiflow.ui.wizard.SourcePanel")
        self.source_panel_class = source.start()
        self.addCleanup(source.stop)
        self.source_panel_class.return_value.exec.return_value = (
            QDialog.DialogCode.Accepted
        )

    @patch("mxbiflow.ui.wizard.ExperimentPanel")
    @patch("mxbiflow.ui.wizard.MXBIPanel")
    @patch("mxbiflow.ui.wizard.require_application")
    def test_closing_the_source_panel_stops_the_wizard(
        self,
        _require_application: Mock,
        mxbi_panel_class: Mock,
        experiment_panel_class: Mock,
    ) -> None:
        self.source_panel_class.return_value.exec.return_value = (
            QDialog.DialogCode.Rejected
        )

        self.assertFalse(run_wizard(Mock()))

        mxbi_panel_class.assert_not_called()
        experiment_panel_class.assert_not_called()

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

        self.source_panel_class.return_value.exec.side_effect = lambda: (
            events.append("source") or QDialog.DialogCode.Accepted
        )

        self.assertTrue(run_wizard(Mock()))
        self.assertEqual(events, ["source", "mxbi", "experiment"])


class SourcePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if QApplication.instance() is None:
            QApplication([])

    def setUp(self) -> None:
        self.directory = tempfile.TemporaryDirectory()
        self.addCleanup(self.directory.cleanup)
        set_base_path(Path(self.directory.name))

    def test_connecting_to_cogmote_cannot_be_chosen_yet(self) -> None:
        from mxbiflow.ui.source_panel import SourcePanel

        panel = SourcePanel()

        self.assertFalse(panel.button_cogmote.isEnabled())

    def test_offline_accepts_the_panel(self) -> None:
        from mxbiflow.ui.source_panel import SourcePanel

        panel = SourcePanel()
        panel.button_offline.click()

        self.assertEqual(panel.result(), QDialog.DialogCode.Accepted)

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
        from mxbiflow.models.animal import AnimalConfig
        from mxbiflow.ui.components.animal import AnimalCard, AnimalOption

        card = AnimalCard(
            None,
            [AnimalOption(name="Mira", rfid_tag="t1")],
            {"detect": {"default": [1, 2]}},
        )
        config = AnimalConfig(
            rfid_tag="t1",
            name="Mira",
            stage="detect",
            level=2,
            stages={"detect": {"reward_ms": 5}},
        )

        card.load_config(config)

        self.assertEqual(card.result, config)
