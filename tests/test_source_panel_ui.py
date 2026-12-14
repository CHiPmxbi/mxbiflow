import os
import tempfile
import unittest
from pathlib import Path

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog

from mxbiflow.core.path import set_base_path
from mxbiflow.ui.source_panel import Source, SourcePanel


class SourcePanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if QApplication.instance() is None:
            QApplication([])

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        set_base_path(Path(directory.name))

    def test_each_button_picks_its_source(self) -> None:
        for button, source in (
            ("button_cogmote", Source.COGMOTE),
            ("button_offline", Source.OFFLINE),
        ):
            panel = SourcePanel()
            getattr(panel, button).click()

            self.assertEqual(panel.result(), QDialog.DialogCode.Accepted)
            self.assertIs(panel.source, source)


if __name__ == "__main__":
    unittest.main()
