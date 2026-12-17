from __future__ import annotations

from PySide6.QtCore import QPoint, Qt, Signal
from PySide6.QtGui import QIntValidator
from PySide6.QtWidgets import (
    QCheckBox,
    QFormLayout,
    QLabel,
    QLineEdit,
    QMenu,
    QVBoxLayout,
    QWidget,
)

from ..card import CardFrame


class DeviceCard[T](CardFrame):
    remove_requested = Signal()

    def __init__(
        self,
        parent: QWidget | None = None,
        *,
        mount_base_fields: bool = True,
    ) -> None:
        super().__init__(parent=parent, object_name="card")

        self.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.customContextMenuRequested.connect(self._open_menu)

        self.setMinimumWidth(260)

        self.layout_main = QVBoxLayout()
        self.setLayout(self.layout_main)
        self.layout_main.setContentsMargins(8, 8, 8, 8)

        self.label_title = QLabel("Device Configuration")
        self.layout_main.addWidget(self.label_title)

        self.layout_config = QFormLayout()
        self.layout_main.addLayout(self.layout_config)

        self.label_enabled = QLabel("Enabled:")
        self.checkbox_enabled = QCheckBox()
        self.checkbox_enabled.setChecked(False)

        self.label_id = QLabel("Device ID:")
        self.line_device_id = QLineEdit("0")
        self.int_validator = QIntValidator(0, 1000, self)
        self.line_device_id.setValidator(self.int_validator)
        if mount_base_fields:
            self.layout_config.addRow(self.label_enabled, self.checkbox_enabled)
            self.layout_config.addRow(self.label_id, self.line_device_id)

    def _open_menu(self, position: QPoint) -> None:
        menu = QMenu(self)
        action_remove = menu.addAction("Remove")
        action_remove.triggered.connect(
            lambda _checked=False: self.remove_requested.emit()
        )
        menu.exec(self.mapToGlobal(position))

    def set_title(self, title: str) -> None:
        self.label_title.setText(title)

    def load_config(self, model: T) -> None:
        raise NotImplementedError

    def problem(self) -> str:
        """Look for the hardware again; why the device cannot run, or empty."""
        return ""

    @property
    def result(self) -> T:
        raise NotImplementedError
