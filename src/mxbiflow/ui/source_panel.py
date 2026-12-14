"""The first panel of a local run: where its configuration comes from (#311).

A run started by hand is either connected to cogmote or offline. Offline reads
the experiment's own files, through the panels that follow. Connecting to
cogmote needs the operator's sign-in through cogmoteGO, which is not there
yet, so it is shown but cannot be chosen.
"""

from PySide6.QtCore import Qt
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QDialog,
    QGridLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from ..core.config_store import ConfigStore
from ..core.path import get_mxbi_panel_config_path
from ..models.panel import MXBIPanelConfig
from .components.countdown import AutoAcceptCountdown


class SourcePanel(QDialog):
    """Pick the run's configuration source; accepted means offline.

    The countdown picks offline, as the other panels continue on their own.
    """

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Configuration Source")

        layout = QVBoxLayout(self)

        self.button_cogmote = QPushButton("Connect to cogmote", self)
        self.button_cogmote.setEnabled(False)
        layout.addWidget(self.button_cogmote)
        note = QLabel(
            "Takes the animals and their configurations from cogmote after you "
            "sign in. Not available yet: it waits for the sign-in through "
            "cogmoteGO.",
            self,
        )
        note.setWordWrap(True)
        note.setStyleSheet("color: gray;")
        layout.addWidget(note)

        self.button_offline = QPushButton("Offline: local files", self)
        layout.addWidget(self.button_offline)
        layout.addWidget(
            QLabel(
                "Uses only the experiment's own files: config/mxbi.json, "
                "config/session.json and db.json.",
                self,
                wordWrap=True,
            )
        )

        buttons = QGridLayout()
        layout.addLayout(buttons)
        self._countdown = AutoAcceptCountdown(self)
        self._button_cancel = QPushButton("Cancel", self)
        buttons.addWidget(self._countdown, 0, 1, alignment=Qt.AlignmentFlag.AlignRight)
        buttons.addWidget(self._button_cancel, 1, 0)

        self.button_offline.clicked.connect(self.accept)
        self._button_cancel.clicked.connect(self.reject)
        self._countdown.timeout.connect(self.accept)

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        seconds = ConfigStore(
            get_mxbi_panel_config_path(), MXBIPanelConfig
        ).value.auto_accept_timeout_seconds
        self._countdown.start(seconds)

    def done(self, result: int) -> None:
        self._countdown.stop()
        super().done(result)
