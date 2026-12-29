"""Personal configuration at the rig. Only the configuration wizard uses a personal session."""

import io
import os
from collections.abc import Sequence
from dataclasses import dataclass
from html import escape

import segno
from cogmote import Configuration, Error, Operator, RigClient
from cogmote import Subject as Candidate
from pydantic import ValidationError
from PySide6.QtCore import QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout, QWidget

from ..driver import MXBIModel
from ..errors import reasons
from ..models.session_config import SessionConfig
from ..models.subject import Subject
from ..scene import SceneManager
from ..ui.components.animal import AnimalOption
from ..ui.panel_source import LocalPanelSource, PanelError, PanelSource
from ..ui.wizard import run_wizard
from ..utils.logger import logger
from .local_database import update_local_database

ERROR_STYLE = "color: #F44336;"
SESSION_ENDED = "Session ended. Sign in again or reopen the wizard to work offline."

CONTROL_LEVELS = ("control", "manage")
"""Access to the device in cogmote that saves the panels and starts a run."""


@dataclass(frozen=True)
class SavedToCogmote:
    """The panels were saved to cogmote; the run uses the configuration it answered with."""

    configuration: SessionConfig


@dataclass(frozen=True)
class SavedLocally:
    """Pending edits stay in memory until the game accepts the run."""

    pending: SessionConfig | None = None


def operator_name(operator: Operator) -> str:
    """The operator's name for people: the name, else the email, else the cogmote ID."""
    return operator.name or operator.email or operator.id


@dataclass(frozen=True)
class OperatorConfiguration:
    """The device's configuration in cogmote, and the revision a save has to name."""

    revision: str
    configuration: SessionConfig

    @classmethod
    def of(cls, answer: Configuration) -> OperatorConfiguration:
        """Read cogmote's ``answer``; raises ``PanelError`` when it is invalid."""
        if answer.configuration is None:
            raise PanelError("the device has no configuration in cogmote")
        try:
            configuration = SessionConfig.model_validate(
                answer.configuration, extra="forbid"
            )
        except ValidationError as error:
            raise PanelError(
                f"the configuration in cogmote is invalid: {'; '.join(reasons(error))}"
            ) from error
        return cls(answer.revision, configuration)


class CogmotePanelSource:
    """The device configuration in cogmote, saved as the signed-in operator.

    The controller checks the operator's permissions and configuration revision.
    """

    def __init__(
        self, operator_api: RigClient, operator: Operator, hardware: LocalPanelSource
    ) -> None:
        self._operator_api = operator_api
        self._hardware = hardware
        self._operator = operator
        self._operator_configuration: OperatorConfiguration | None = None
        self._run_configuration: SessionConfig | None = None
        self._animal_options: tuple[AnimalOption, ...] | None = None
        self._notice = ""

    @property
    def operator(self) -> Operator:
        return self._operator

    @property
    def animals_origin(self) -> str:
        return "the cogmote configuration or CogMatrix"

    @property
    def read_only(self) -> str:
        level = self._operator.level
        if level in CONTROL_LEVELS:
            return ""
        return (
            f"{operator_name(self._operator)} has {level or 'no'} access to this "
            "device in cogmote; control is needed to save or start a run. Sign out "
            "to run offline."
        )

    @property
    def notice(self) -> str:
        return self._notice

    @property
    def run_configuration(self) -> SessionConfig:
        """The configuration after the last save, which the run starts from."""
        assert self._run_configuration is not None, (
            "the panels continued without a save"
        )
        return self._run_configuration

    def _load(self) -> OperatorConfiguration:
        if self._operator_api.operator is not self._operator:
            raise PanelError(SESSION_ENDED)
        if self._operator_configuration is None:
            try:
                answer = self._operator_api.load_config()
            except Error as error:
                raise PanelError(
                    f"cannot read the cogmote configuration: {error}"
                ) from error
            self._operator_configuration = OperatorConfiguration.of(answer)
        return self._operator_configuration

    def hardware(self) -> MXBIModel:
        return self._hardware.hardware()

    def save_hardware(self, hardware: MXBIModel) -> None:
        self._hardware.save_hardware(hardware)

    def experimenters(self) -> list[str]:
        return [operator_name(self._operator)]

    def session(self) -> SessionConfig:
        session = self._load().configuration
        return session.model_copy(
            update={"experimenter": operator_name(self._operator)}
        )

    def animals(self) -> tuple[AnimalOption, ...]:
        """The configuration's subjects, then CogMatrix's that may be added.

        A subject without a name or exactly one RFID tag, or named like another, is
        not offered; the notice says so. Those offered go to the rig's own ``db.json``.
        """
        if self._animal_options is None:
            configuration = self._load().configuration
            subjects = configuration.subjects
            unavailable = ""
            try:
                candidates = self._operator_api.search_subjects()
                if len(candidates) == 50:
                    unavailable = "Showing the first 50 CogMatrix results."
            except Error as error:
                if self._operator_api.operator is None:
                    raise PanelError(SESSION_ENDED) from error
                candidates = []
                unavailable = (
                    "Connect CogMatrix in cogmote to add other animals."
                    if error.code == "cogmatrix_not_connected"
                    else f"cannot list other animals to add: {error}"
                )
            self._animal_options, skipped = _offered(subjects, candidates)
            self._notice = " ".join(text for text in (unavailable, skipped) if text)
            update_local_database(
                animals={
                    option.name: option.rfid_tag for option in self._animal_options
                }
            )
        return self._animal_options

    def save_session(self, config: SessionConfig) -> None:
        missing = [subject.name for subject in config.subjects if subject.id is None]
        if config.cogmatrix.enabled and missing:
            raise PanelError(
                f"not saved: {', '.join(missing)} not in {self.animals_origin}"
            )
        try:
            answer = self._operator_api.save_config(
                revision=self._load().revision,
                configuration=config.model_dump(mode="json"),
            )
        except Error as error:
            if error.code == "revision_stale":
                self._operator_configuration = None
                self._animal_options = None
            if self._operator_api.operator is None:
                raise PanelError(
                    f"Not saved. {SESSION_ENDED}", reloaded=True
                ) from error
            raise _not_saved(error) from error
        self._operator_configuration = OperatorConfiguration.of(answer)
        self._run_configuration = self._operator_configuration.configuration
        self._animal_options = None


def _offered(
    subjects: Sequence[Subject], candidates: Sequence[Candidate]
) -> tuple[tuple[AnimalOption, ...], str]:
    """``subjects`` and the ``candidates`` that can be added to them, and why the
    others cannot."""
    options = {
        subject.name: AnimalOption(subject.name, subject.rfid_tag, subject.id)
        for subject in subjects
    }
    skipped: list[str] = []
    unnamed = 0
    for candidate in candidates:
        name = candidate.name
        tags = candidate.rfid_tags
        if not name.strip():
            unnamed += 1
        elif name in options:
            if options[name].id != candidate.id:
                skipped.append(f"several CogMatrix subjects are named {name}")
        elif len(tags) != 1:
            skipped.append(
                f"{name} has {len(tags)} RFID tags in CogMatrix; an MXBI "
                "animal needs exactly one"
            )
        else:
            options[name] = AnimalOption(name, tags[0], candidate.id)
    if unnamed:
        skipped.append(f"{unnamed} CogMatrix subjects have no name")
    notice = f"Not offered: {'; '.join(skipped)}." if skipped else ""
    return tuple(options.values()), notice


def _not_saved(error: Error) -> PanelError:
    """Why cogmote did not save, for the operator."""
    match error.code, error.status:
        case "unreachable", _:
            return PanelError(
                "Cannot reach cogmote. Save unconfirmed. Check the configuration before retrying."
            )
        case "revision_stale", _:
            return PanelError(
                "not saved: the configuration changed in cogmote since it was "
                "loaded. It is loaded again: check it and save again.",
                reloaded=True,
            )
        case "run_active", _:
            return PanelError(
                "not saved: a run is active on this device; save after it ends"
            )
        case "cogmatrix_not_connected", _:
            return PanelError(
                "not saved: connect CogMatrix in cogmote, then save again"
            )
        case _, 403:
            return PanelError(
                f"not saved: your account has no control of this device ({error})"
            )
        case _:
            return PanelError(f"not saved: {error}")


class CogmoteRig:
    """Keep personal configuration separate from the local experiment files."""

    def __init__(self, operator_api: RigClient | None = None, note: str = "") -> None:
        self._operator_api = operator_api
        self._local_source = LocalPanelSource()
        self._cogmote_source: CogmotePanelSource | None = None
        self._note = note
        if operator_api and operator_api.operator:
            self._cogmote_source = CogmotePanelSource(
                operator_api, operator_api.operator, self._local_source
            )

    @property
    def source(self) -> PanelSource:
        # Only explicit sign-out switches an online wizard back to local files.
        return self._cogmote_source or self._local_source

    @property
    def can_sign_in(self) -> bool:
        return self._operator_api is not None

    @property
    def signed_in(self) -> bool:
        return (
            self._operator_api is not None and self._operator_api.operator is not None
        )

    @property
    def saved(self) -> SavedToCogmote | SavedLocally:
        """Where the panels saved, once both of them continued."""
        if self._cogmote_source is None:
            return SavedLocally(self._local_source.pending)
        if not self.signed_in:
            raise PanelError("Session ended before the configuration was saved.")
        return SavedToCogmote(self._cogmote_source.run_configuration)

    def status(self) -> str:
        if self._cogmote_source is not None:
            if not self.signed_in:
                return SESSION_ENDED
            name = operator_name(self._cogmote_source.operator)
            return f"Signed in: {name}, connected to cogmote"
        return " ".join(
            part
            for part in ("Offline: the experiment's own files.", self._note)
            if part
        )

    def sign_in(self, parent: QWidget) -> None:
        if self._operator_api is None:
            return
        dialog = SignInDialog(self._operator_api, parent)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.operator is not None:
            self._cogmote_source = CogmotePanelSource(
                self._operator_api, dialog.operator, self._local_source
            )

    def sign_out(self) -> None:
        if self._operator_api is None:
            return
        self._cogmote_source = None
        self._note = ""
        try:
            self._operator_api.sign_out()
        except Error as error:
            raise PanelError(
                f"Signed out locally. Revocation failed: {error}"
            ) from error


class SignInDialog(QDialog):
    """Display only the public grant. The SDK schedules token requests."""

    def __init__(self, operator_api: RigClient, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Sign in to cogmote")
        self._operator_api = operator_api
        self.operator: Operator | None = None

        layout = QVBoxLayout(self)
        self.label_code = QLabel(self, wordWrap=True)
        self.label_code.setOpenExternalLinks(True)
        layout.addWidget(self.label_code)
        self.label_qr = QLabel(self)
        layout.addWidget(self.label_qr)
        self.label_error = QLabel(self, wordWrap=True)
        self.label_error.setStyleSheet(ERROR_STYLE)
        layout.addWidget(self.label_error)
        self.button_retry = QPushButton("Try again", self)
        layout.addWidget(self.button_retry)
        self.button_cancel = QPushButton("Cancel", self)
        layout.addWidget(self.button_cancel)

        self._poll = QTimer(self)
        self._poll.setInterval(500)
        self._poll.timeout.connect(self.refresh)
        self.button_retry.clicked.connect(self.start)
        self.button_cancel.clicked.connect(self.reject)

        self.start()

    def start(self) -> None:
        self.label_error.clear()
        self.button_retry.hide()
        try:
            grant = self._operator_api.sign_in()
        except Error as error:
            self._failed(f"cannot start the sign-in: {error}")
            return
        uri = escape(grant.verification_uri)
        self.label_code.setText(
            f"Scan the code with your phone, or open <a href='{uri}'>{uri}</a> "
            f"and enter <b>{escape(grant.user_code)}</b>."
        )
        self.label_qr.setPixmap(
            _qr_code(grant.verification_uri_complete or grant.verification_uri)
        )
        self.label_qr.show()
        self._poll.start()

    def refresh(self) -> None:
        try:
            self.operator = self._operator_api.poll()
        except Error as error:
            self._failed(f"the sign-in ended: {error}")
            return
        if self.operator is not None:
            self.accept()

    def _failed(self, message: str) -> None:
        self._poll.stop()
        self.label_code.clear()
        self.label_qr.clear()
        self.label_qr.hide()
        self.label_error.setText(message)
        self.button_retry.show()

    def reject(self) -> None:
        if self._poll.isActive():
            try:
                self._operator_api.sign_out()
            except Error as error:
                logger.warning("cannot cancel the pending sign-in: %s", error)
        super().reject()

    def done(self, result: int) -> None:
        self._poll.stop()
        super().done(result)


def _qr_code(url: str) -> QPixmap:
    buffer = io.BytesIO()
    segno.make(url).save(buffer, kind="png", scale=5, border=2)
    pixmap = QPixmap()
    pixmap.loadFromData(buffer.getvalue())
    return pixmap


def run_rig_wizard(
    scene_manager: SceneManager,
) -> SavedToCogmote | SavedLocally | None:
    """Run the panels of a run started by hand; ``None`` when they are closed.

    The panels save to cogmote when the operator is signed in at the end, else
    to the experiment's own files.
    """
    origin = os.getenv("COGMOTE_URL")
    client_id = os.getenv("COGMOTE_CLIENT_ID")
    device = os.getenv("COGMOTE_DEVICE_CODE")
    if not (origin and client_id and device):
        rig = CogmoteRig(note="Sign-in unavailable: cogmote is not configured.")
        return rig.saved if run_wizard(scene_manager, rig) else None
    try:
        client = RigClient(origin, client_id, device)
    except Error as error:
        rig = CogmoteRig(note=f"Sign-in unavailable: {error}")
        return rig.saved if run_wizard(scene_manager, rig) else None
    with client:
        rig = CogmoteRig(client)
        return rig.saved if run_wizard(scene_manager, rig) else None
