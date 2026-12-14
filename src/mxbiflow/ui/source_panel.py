"""The first panel of a run started by hand: where its configuration comes from (#311).

A run started by hand is either connected to cogmote or offline. Connected, it
is a run from cogmote that the operator signs in to and checks at the rig
(:mod:`mxbiflow.cogsoma.operator_panel`). Offline, it reads only the
experiment's own files, through the wizard.
"""

from enum import Enum, auto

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
from .application import require_application
from .components.countdown import AutoAcceptCountdown


class Source(Enum):
    """Where a run started by hand takes its configuration from."""

    COGMOTE = auto()
    OFFLINE = auto()


class SourcePanel(QDialog):
    """Pick the run's configuration source.

    The countdown picks offline, as the other local panels continue on their
    own.
    """

    def __init__(self) -> None:
        super().__init__()
        self.setWindowTitle("Configuration Source")
        self.source: Source | None = None

        layout = QVBoxLayout(self)

        self.button_cogmote = QPushButton("Connect to cogmote", self)
        layout.addWidget(self.button_cogmote)
        layout.addWidget(
            QLabel(
                "Sign in, then take the animals and their configurations from "
                "cogmote. The run is reported to cogmote like a run started there.",
                self,
                wordWrap=True,
            )
        )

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

        self.button_cogmote.clicked.connect(lambda: self._choose(Source.COGMOTE))
        self.button_offline.clicked.connect(lambda: self._choose(Source.OFFLINE))
        self._button_cancel.clicked.connect(self.reject)
        self._countdown.timeout.connect(lambda: self._choose(Source.OFFLINE))

    def _choose(self, source: Source) -> None:
        self.source = source
        self.accept()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        seconds = ConfigStore(
            get_mxbi_panel_config_path(), MXBIPanelConfig
        ).value.auto_accept_timeout_seconds
        self._countdown.start(seconds)

    def done(self, result: int) -> None:
        self._countdown.stop()
        super().done(result)


def choose_source() -> Source | None:
    """Ask where the run's configuration comes from; ``None`` when closed."""
    _application = require_application()
    panel = SourcePanel()
    if panel.exec() != QDialog.DialogCode.Accepted:
        return None
    return panel.source
