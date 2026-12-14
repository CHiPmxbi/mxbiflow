"""The panel of a run started by hand and connected to cogmote (#311).

The operator at the rig signs in with their own CogID account. cogmoteGO runs
the sign-in and keeps the tokens; this panel only shows its code and URL, as
text and as a QR code. The sign-in lasts until someone signs out here, so the
panel may open with someone already signed in.

The panel shows the subjects of the device's configuration in cogmote. A
changed stage or level is saved to cogmote as the operator when they press the
subject's Save; the run then starts from cogmote's configuration, as a run
started from cogmote does. Every failure is shown in the panel.
"""

import io
from collections.abc import Mapping, Sequence
from dataclasses import dataclass

import httpx
import segno
from pymotego import Client, Operator
from pymotego import SubjectConfig as SavedConfig
from pymotego.errors import CogmoteError, ProblemError
from PySide6.QtCore import QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import (
    QComboBox,
    QDialog,
    QGridLayout,
    QGroupBox,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
)

from ..ui.application import require_application
from .config.cogmote_config import (
    CogmoteConfigError,
    experiment_config,
    read_cogmote_config,
)
from .dto.cogmote import ExperimentSubject, SubjectConfig

POLL_MS = 2000
"""How often the panel asks cogmoteGO about a pending sign-in."""

ERROR_STYLE = "color: #F44336;"

type StageLevelTables = Mapping[str, Mapping[str, Sequence[int]]]
"""Per stage, per animal name (or ``default``), the levels it offers."""

_REQUEST_ERRORS = (CogmoteError, httpx.HTTPError)


@dataclass
class _SubjectRow:
    subject: ExperimentSubject
    stage: QComboBox
    level: QComboBox
    save: QPushButton

    def chosen(self) -> tuple[str, int]:
        return self.stage.currentText(), int(self.level.currentText())

    def changed(self) -> bool:
        config = self.subject.config
        return self.chosen() != (config.stage, config.level)


class OperatorPanel(QDialog):
    """Sign the operator in and let them check and save the subjects.

    Accepted means the operator is signed in, no change is left unsaved, and
    the run may start from cogmote's configuration.
    """

    def __init__(self, stage_level_tables: StageLevelTables, client: Client) -> None:
        super().__init__()
        self.setWindowTitle("Connected to cogmote")
        self._tables = stage_level_tables
        self._client = client
        self._rows: list[_SubjectRow] = []

        layout = QVBoxLayout(self)

        operator = QGroupBox("Operator", self)
        operator_layout = QVBoxLayout(operator)
        self.label_operator = QLabel(operator, wordWrap=True)
        operator_layout.addWidget(self.label_operator)
        self.label_code = QLabel(operator, wordWrap=True)
        self.label_code.setOpenExternalLinks(True)
        operator_layout.addWidget(self.label_code)
        self.label_qr = QLabel(operator)
        operator_layout.addWidget(self.label_qr)
        operator_buttons = QHBoxLayout()
        self.button_sign_in = QPushButton("Sign in", operator)
        self.button_sign_out = QPushButton("Sign out", operator)
        operator_buttons.addWidget(self.button_sign_in)
        operator_buttons.addWidget(self.button_sign_out)
        operator_layout.addLayout(operator_buttons)
        layout.addWidget(operator)

        self.group_subjects = QGroupBox("Animals in cogmote", self)
        self._subjects_layout = QGridLayout(self.group_subjects)
        layout.addWidget(self.group_subjects)

        self.label_error = QLabel(self, wordWrap=True)
        self.label_error.setStyleSheet(ERROR_STYLE)
        layout.addWidget(self.label_error)

        buttons = QHBoxLayout()
        self._button_cancel = QPushButton("Cancel", self)
        self.button_continue = QPushButton("Continue", self)
        buttons.addWidget(self._button_cancel)
        buttons.addWidget(self.button_continue)
        layout.addLayout(buttons)

        self._poll = QTimer(self)
        self._poll.setInterval(POLL_MS)
        self._poll.timeout.connect(self.refresh_operator)

        self.button_sign_in.clicked.connect(self._on_sign_in)
        self.button_sign_out.clicked.connect(self._on_sign_out)
        self._button_cancel.clicked.connect(self.reject)
        self.button_continue.clicked.connect(self._on_continue)

        self.refresh_operator()
        self.load_subjects()

    # The operator

    def refresh_operator(self) -> Operator | None:
        """Show the operator's sign-in as cogmoteGO has it now."""
        try:
            operator = self._client.operator()
        except _REQUEST_ERRORS as error:
            self._poll.stop()
            self.label_operator.setText("Sign-in state unknown")
            self._show_error(f"cannot ask cogmoteGO about the sign-in: {error}")
            return None
        self._show_operator(operator)
        return operator

    def _show_operator(self, operator: Operator) -> None:
        pending = operator.state == "pending" and operator.pending is not None
        if operator.state == "signed_in":
            who = operator.name or operator.email or operator.subject
            self.label_operator.setText(f"Signed in: {who}")
        elif pending:
            self.label_operator.setText("Waiting for approval")
        else:
            self.label_operator.setText("Not signed in")
            if operator.error:
                self._show_error(f"the last sign-in ended: {operator.error}")
        if pending and operator.pending is not None:
            grant = operator.pending
            url = grant.verification_uri_complete or grant.verification_uri
            self.label_code.setText(
                f"Scan the code, or open <a href='{grant.verification_uri}'>"
                f"{grant.verification_uri}</a> and enter <b>{grant.user_code}</b>."
            )
            self.label_qr.setPixmap(_qr_code(url))
            self.label_qr.show()
            self._poll.start()
        else:
            self.label_code.clear()
            self.label_qr.clear()
            self.label_qr.hide()
            self._poll.stop()
        self.button_sign_out.setEnabled(operator.state != "signed_out")

    def _on_sign_in(self) -> None:
        self.label_error.clear()
        try:
            self._client.operator_sign_in()
        except _REQUEST_ERRORS as error:
            self._show_error(f"cannot start the sign-in: {error}")
        self.refresh_operator()

    def _on_sign_out(self) -> None:
        self.label_error.clear()
        try:
            self._client.operator_sign_out()
        except _REQUEST_ERRORS as error:
            self._show_error(f"cannot sign out: {error}")
        self.refresh_operator()

    # The subjects

    def load_subjects(self) -> None:
        """Show the subjects of the device configuration that cogmoteGO has now."""
        for row in self._rows:
            for widget in (row.stage, row.level, row.save):
                widget.deleteLater()
        while self._subjects_layout.count():
            item = self._subjects_layout.takeAt(0)
            if item is not None and (widget := item.widget()) is not None:
                widget.deleteLater()
        self._rows = []
        try:
            experiment = experiment_config(read_cogmote_config(self._client))
        except CogmoteConfigError as error:
            self._show_error(str(error))
            return
        for column, title in enumerate(("Animal", "RFID tag", "Stage", "Level")):
            self._subjects_layout.addWidget(QLabel(f"<b>{title}</b>"), 0, column)
        for index, subject in enumerate(experiment.subjects, start=1):
            self._add_row(index, subject)

    def _add_row(self, index: int, subject: ExperimentSubject) -> None:
        parent = self.group_subjects
        stage = QComboBox(parent)
        stage.addItems(list(self._tables))
        if subject.config.stage not in self._tables:
            stage.addItem(subject.config.stage)
        stage.setCurrentText(subject.config.stage)
        level = QComboBox(parent)
        save = QPushButton("Save", parent)
        row = _SubjectRow(subject, stage, level, save)
        self._fill_levels(row, keep=subject.config.level)
        stage.currentTextChanged.connect(lambda _text: self._on_stage_changed(row))
        level.currentTextChanged.connect(lambda _text: self._sync_save(row))
        save.clicked.connect(lambda: self._on_save(row))
        tags = ", ".join(subject.rfid_tags)
        for column, widget in enumerate(
            (QLabel(subject.name, parent), QLabel(tags, parent), stage, level, save)
        ):
            self._subjects_layout.addWidget(widget, index, column)
        self._rows.append(row)
        self._sync_save(row)

    def _fill_levels(self, row: _SubjectRow, *, keep: int | None) -> None:
        table = self._tables.get(row.stage.currentText(), {})
        levels = [*(table.get(row.subject.name) or table.get("default") or [0])]
        if keep is not None and keep not in levels:
            levels.append(keep)
        row.level.blockSignals(True)
        row.level.clear()
        row.level.addItems([str(level) for level in levels])
        row.level.setCurrentText(str(keep if keep is not None else levels[0]))
        row.level.blockSignals(False)

    def _on_stage_changed(self, row: _SubjectRow) -> None:
        config = row.subject.config
        keep = config.level if row.stage.currentText() == config.stage else None
        self._fill_levels(row, keep=keep)
        self._sync_save(row)

    def _sync_save(self, row: _SubjectRow) -> None:
        row.save.setEnabled(row.changed())

    def _on_save(self, row: _SubjectRow) -> None:
        stage, level = row.chosen()
        config = SavedConfig(stage=stage, level=level, stages=row.subject.config.stages)
        self.label_error.clear()
        try:
            self._client.put_subject(row.subject.id, config)
        except ProblemError as error:
            self.refresh_operator()
            self._show_error(_save_refused(row.subject.name, error))
            if error.status != 502:
                return
        except _REQUEST_ERRORS as error:
            self._show_error(f"cannot save {row.subject.name}: {error}")
            return
        row.subject = row.subject.model_copy(
            update={
                "config": SubjectConfig(stage=stage, level=level, stages=config.stages)
            }
        )
        self._sync_save(row)

    # Continuing

    def _on_continue(self) -> None:
        operator = self.refresh_operator()
        if operator is None:
            return
        if operator.state != "signed_in":
            self._show_error("sign in before the run starts")
            return
        if not self._rows:
            self._show_error("cogmote sent no animals for this device")
            return
        unsaved = [row.subject.name for row in self._rows if row.changed()]
        if unsaved:
            self._show_error(f"save or undo the changes of {', '.join(unsaved)} first")
            return
        self.accept()

    def _show_error(self, message: str) -> None:
        self.label_error.setText(message)

    def done(self, result: int) -> None:
        self._poll.stop()
        super().done(result)


def _save_refused(name: str, error: ProblemError) -> str:
    """Why cogmote did not save ``name``'s configuration, for the operator."""
    match error.status:
        case 401:
            return (
                f"{name} was not saved: cogmote did not accept your sign-in "
                f"({error}). Sign in again, then save."
            )
        case 403:
            return f"{name} was not saved: your account has no control of this device"
        case 409:
            return f"{name} was not saved: {error}"
        case 502:
            return (
                f"{name} was saved, but cogmoteGO could not fetch the configuration "
                f"again: {error}"
            )
        case _:
            return f"{name} was not saved: {error}"


def _qr_code(url: str) -> QPixmap:
    buffer = io.BytesIO()
    segno.make(url).save(buffer, kind="png", scale=5, border=2)
    pixmap = QPixmap()
    pixmap.loadFromData(buffer.getvalue())
    return pixmap


def run_operator_panel(stage_level_tables: StageLevelTables) -> bool:
    """Run the operator panel; ``False`` when it is closed without continuing."""
    _application = require_application()
    with Client() as client:
        panel = OperatorPanel(stage_level_tables, client)
        return panel.exec() == QDialog.DialogCode.Accepted
