"""Dialogs stay inside the screen and scroll their groups (#320)."""

import os
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import (
    QApplication,
    QDialog,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mxbiflow.ui.components.fit_screen import ContentScrollArea, fit_to_screen


class Panel(QDialog):
    def __init__(self, content_height: int) -> None:
        super().__init__()
        layout = QVBoxLayout(self)
        content = QWidget()
        column = QVBoxLayout(content)
        # Rows that would squeeze far below their natural height.
        for index in range(content_height // 30):
            label = QLabel(f"row {index}")
            label.setMinimumHeight(1)
            column.addWidget(label)
        self.area = ContentScrollArea(content, self)
        layout.addWidget(self.area, 1)
        self.button = QPushButton("Continue", self)
        layout.addWidget(self.button)

    def showEvent(self, event: object) -> None:
        super().showEvent(event)  # type: ignore[arg-type]
        fit_to_screen(self)


class FitScreenTests(unittest.TestCase):
    application: QApplication

    @classmethod
    def setUpClass(cls) -> None:
        application = QApplication.instance()
        cls.application = (
            application if isinstance(application, QApplication) else QApplication([])
        )

    def show(self, panel: Panel) -> None:
        self.addCleanup(panel.close)
        panel.show()
        for _ in range(3):
            self.application.processEvents()

    def test_a_small_panel_is_as_large_as_its_content(self) -> None:
        panel = Panel(content_height=150)
        self.show(panel)

        self.assertEqual(panel.area.verticalScrollBar().maximum(), 0)

    def test_a_tall_panel_stays_on_screen_and_scrolls_instead_of_squeezing(
        self,
    ) -> None:
        available = QApplication.primaryScreen().availableGeometry()
        panel = Panel(content_height=available.height() * 2)
        self.show(panel)

        self.assertLessEqual(panel.height(), available.height())
        self.assertGreater(panel.area.verticalScrollBar().maximum(), 0)
        content = panel.area.widget()
        assert content is not None
        self.assertEqual(content.height(), content.sizeHint().height())
        self.assertTrue(panel.button.isVisible())


if __name__ == "__main__":
    unittest.main()
