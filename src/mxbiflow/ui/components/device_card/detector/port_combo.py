"""The serial ports this machine has, and the configured one even when it is missing."""

from pathlib import Path

from PySide6.QtWidgets import QComboBox

from .....utils.serial import get_all_ports

MISSING_STYLE = "QComboBox { color: #F44336; }"


class PortCombo(QComboBox):
    def __init__(self) -> None:
        super().__init__()
        self._ports: list[str] = []
        self._show(port="")

    @property
    def port(self) -> str:
        return self.currentData() or ""

    def select(self, port: str) -> None:
        self._show(port=port)

    def problem(self) -> str:
        """Look for the ports again; why the chosen one cannot be used, or empty."""
        if get_all_ports() != self._ports and not self.view().isVisible():
            self._show(port=self.port)
        missing = self._missing(self.port)
        self.setStyleSheet(MISSING_STYLE if missing else "")
        if not self.port:
            return "No serial port found. Plug the reader in or disable the detector."
        if missing:
            return (
                f"{self.port} not found. Plug it in, choose another port or disable "
                "the detector."
            )
        return ""

    def _show(self, *, port: str) -> None:
        """List the ports with ``port`` chosen; without one, the first is chosen."""
        self._ports = get_all_ports()
        self.clear()
        for found in self._ports:
            self.addItem(found, found)
        if port and port not in self._ports:
            text = f"{port} (missing)" if self._missing(port) else port
            self.insertItem(0, text, port)
        self.setCurrentIndex(self.findData(port) if port else 0)

    def _missing(self, port: str) -> bool:
        # A link such as /dev/serial/by-id/... works but is not listed.
        return port not in self._ports and not Path(port).exists()
