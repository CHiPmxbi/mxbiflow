from __future__ import annotations

from PySide6.QtWidgets import (
    QComboBox,
    QFormLayout,
    QGroupBox,
    QLabel,
    QSpinBox,
    QWidget,
)

from mxbiflow.driver import MXBIModel
from mxbiflow.driver.screen import get_screen_size

MISSING_STYLE = "QComboBox { color: #B26A00; }"


class BaseConfig(QGroupBox):
    def __init__(self, parent: QWidget | None) -> None:
        super().__init__(parent)

        self.setTitle("Base config")

        self._layout = QFormLayout()
        self.setLayout(self._layout)

        self._label_screen = QLabel("screen:")
        self._combo_screen = QComboBox()

        self._screens = [(s.width, s.height) for s in get_screen_size()]
        for width, height in self._screens:
            self._combo_screen.addItem(f"{width} * {height}", (width, height))
        self._combo_screen.currentIndexChanged.connect(self._mark_screen)
        self._layout.addRow(self._label_screen, self._combo_screen)

        self._label_auto_accept = QLabel("auto accept (s):")
        self._spin_auto_accept = QSpinBox()
        self._spin_auto_accept.setRange(0, 3600)
        self._spin_auto_accept.setSpecialValueText("Disabled")
        self._layout.addRow(self._label_auto_accept, self._spin_auto_accept)

    @property
    def screen_size(self) -> tuple[int, int]:
        return self._combo_screen.currentData()

    @property
    def auto_accept_timeout(self) -> int:
        return self._spin_auto_accept.value()

    def load_from_model(self, model: MXBIModel) -> None:
        # The list is only what the display reports; another size runs too, so it
        # is kept and marked, not refused.
        size = model.screen_size
        sizes = [
            self._combo_screen.itemData(i) for i in range(self._combo_screen.count())
        ]
        if size not in sizes:
            sizes.append(size)
            self._combo_screen.addItem(f"{size[0]} * {size[1]} (missing)", size)
        self._combo_screen.setCurrentIndex(sizes.index(size))

    def _mark_screen(self) -> None:
        found = self._combo_screen.currentData() in self._screens
        self._combo_screen.setStyleSheet("" if found else MISSING_STYLE)

    def load_auto_accept_timeout(self, timeout_seconds: int) -> None:
        self._spin_auto_accept.setValue(timeout_seconds)

    def apply_to_model(self, model: MXBIModel) -> None:
        model.screen_size = self._combo_screen.currentData()
