"""A run started by hand at the rig: offline, or connected once the operator signs in.

The wizard's device and experiment panels open offline, on the experiment's own file.
The device panel's Sign in opens :class:`SignInDialog`: cogmoteGO runs the operator's
CogID sign-in and keeps the tokens, and the dialog shows its code and URL, as text and
as a QR code. Signed in, both panels read the device's configuration from cogmote and
save it there as the operator (:class:`CogmotePanelSource`), and the run is a run from
cogmote. A sign-in cogmoteGO already holds when the panels open counts.

cogmote creates the run's CogMatrix session for the operator of the last save.
"""

import io
from collections.abc import Sequence
from dataclasses import dataclass

import httpx
import segno
from cogmatrix import DeviceAPI, DeviceAPIError, DeviceSubject
from cogmatrix.auth import AuthenticationError
from pydantic import ValidationError
from pymotego import (
    CogmoteError,
    Operator,
    OperatorAuth,
    OperatorConfig,
    OperatorConfigRevision,
    ProblemError,
)
from PySide6.QtCore import QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout, QWidget

from ..driver import MXBIModel
from ..errors import reasons
from ..models.session import SessionConfig
from ..models.subject import Subject
from ..scene import SceneManager
from ..ui.components.animal import AnimalOption
from ..ui.panel_source import LocalPanelSource, PanelError, PanelSource
from ..ui.wizard import run_wizard
from ..utils.logger import logger
from .dto.remote import RemoteSessionConfig
from .local_database import update_local_database

POLL_MS = 2000
"""How often the sign-in dialog asks cogmoteGO about a pending sign-in."""

ERROR_STYLE = "color: #F44336;"

RFID_SCHEME = "rfid"
"""The CogMatrix identifier scheme that holds an MXBI animal's RFID tag."""

CONTROL_LEVELS = ("control", "manage")
"""Access to the device in cogmote that saves the panels and starts a run."""


@dataclass(frozen=True)
class SavedToCogmote:
    """The panels were saved to cogmote; the run uses the configuration it answered with."""

    configuration: RemoteSessionConfig


@dataclass(frozen=True)
class SavedLocally:
    """The panels were saved to the experiment's own file."""


def operator_name(operator: Operator) -> str:
    """The operator's name for people: the name, else the email, else the CogID subject."""
    return operator.name or operator.email or operator.subject or "unknown"


@dataclass(frozen=True)
class OperatorConfiguration:
    """The device's configuration in cogmote, and the revision a save has to name."""

    revision: str
    configuration: RemoteSessionConfig

    @classmethod
    def of(cls, answer: OperatorConfigRevision) -> OperatorConfiguration:
        """Read cogmote's ``answer``; raises :class:`PanelError` when it is invalid."""
        if answer.configuration is None:
            raise PanelError("the device has no configuration in cogmote")
        try:
            configuration = RemoteSessionConfig.model_validate(
                answer.configuration, extra="forbid"
            )
        except ValidationError as error:
            raise PanelError(
                f"the configuration in cogmote is invalid: {'; '.join(reasons(error))}"
            ) from error
        return cls(answer.revision, configuration)


class CogmotePanelSource:
    """The device configuration in cogmote, saved as the signed-in operator.

    The panels load the current configuration (``GET /operator/config``) and save it whole
    with one request (``PUT /operator/config``): the hardware preset, the run settings and
    the subjects, or nothing. The experimenter is the operator. Animals that
    may take part are the configuration's subjects and CogMatrix's, which the rig
    lists with its own identity.
    """

    def __init__(self, operator_config: OperatorConfig, operator: Operator) -> None:
        self._operator_config = operator_config
        self._operator = operator
        self._operator_configuration: OperatorConfiguration | None = None
        self._run_configuration: RemoteSessionConfig | None = None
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
    def run_configuration(self) -> RemoteSessionConfig:
        """The configuration after the last save, which the run starts from."""
        assert self._run_configuration is not None, (
            "the panels continued without a save"
        )
        return self._run_configuration

    def _load(self) -> OperatorConfiguration:
        if self._operator_configuration is None:
            try:
                answer = self._operator_config.load()
            except CogmoteError as error:
                raise PanelError(
                    f"cannot read the cogmote configuration: {error}"
                ) from error
            self._operator_configuration = OperatorConfiguration.of(answer)
        return self._operator_configuration

    def hardware(self) -> MXBIModel:
        return self._load().configuration.experiment_config.hardware

    def save_hardware(self, hardware: MXBIModel) -> None:
        self._save(
            self._load().configuration.experiment_config.session, hardware=hardware
        )

    def experimenters(self) -> list[str]:
        return [operator_name(self._operator)]

    def session(self) -> SessionConfig:
        session = self._load().configuration.experiment_config.session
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
            subjects = configuration.experiment_config.session.subjects
            candidates, unavailable = _cogmatrix_subjects(
                configuration.cogsoma_config.cogmatrix.url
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
        self._save(config)

    def _save(
        self, session: SessionConfig, *, hardware: MXBIModel | None = None
    ) -> None:
        """Save as the operator; cogmote keeps its protocol, repository and experimenter."""
        missing = [subject.name for subject in session.subjects if subject.id is None]
        if missing:
            raise PanelError(
                f"not saved: {', '.join(missing)} not in {self.animals_origin}"
            )
        try:
            answer = self._operator_config.save(
                revision=self._load().revision,
                session=session.model_dump(mode="json"),
                hardware=None if hardware is None else hardware.model_dump(mode="json"),
            )
        except ProblemError as error:
            if error.code == "revision_stale":
                self._operator_configuration = None
                self._animal_options = None
            raise _not_saved(error) from error
        except CogmoteError as error:
            raise PanelError(f"not saved: cannot reach cogmoteGO: {error}") from error
        self._operator_configuration = OperatorConfiguration.of(answer)
        self._run_configuration = self._operator_configuration.configuration
        self._animal_options = None


def _cogmatrix_subjects(url: str | None) -> tuple[list[DeviceSubject], str]:
    """CogMatrix's subjects, and why there are none."""
    if url is None:
        return (
            [],
            "Without CogMatrix, animals are added to the configuration in cogmote.",
        )
    try:
        with DeviceAPI(url) as device_api:
            return device_api.list_subjects(), ""
    except (DeviceAPIError, AuthenticationError, httpx.HTTPError) as error:
        return [], f"cannot list other animals to add: {error}"


def _offered(
    subjects: Sequence[Subject], candidates: Sequence[DeviceSubject]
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
        tags = [i.value for i in candidate.identifiers if i.scheme == RFID_SCHEME]
        if name is None:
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


def _not_saved(error: ProblemError) -> PanelError:
    """Why cogmote did not save, for the operator."""
    match error.code, error.status:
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
        case "cogid_sign_in_required", _:
            return PanelError(
                "not saved: sign in to cogmote in a browser once, then save again"
            )
        case _, 401:
            return PanelError(
                f"not saved: cogmote did not accept your sign-in ({error}). "
                "Sign out, sign in again, then save."
            )
        case _, 403:
            return PanelError(
                f"not saved: your account has no control of this device ({error})"
            )
        case _:
            return PanelError(f"not saved: {error}")


class CogmoteRig:
    """The operator's sign-in at the rig, through cogmoteGO.

    Signed in, the panels use :class:`CogmotePanelSource`; otherwise the
    experiment's own files. When cogmoteGO cannot be reached the panels are
    offline and say why.
    """

    def __init__(self, auth: OperatorAuth, operator_config: OperatorConfig) -> None:
        self._auth = auth
        self._operator_config = operator_config
        self._local_source = LocalPanelSource()
        self._cogmote_source: CogmotePanelSource | None = None
        self._note = ""
        try:
            operator = auth.operator()
        except CogmoteError as error:
            self._note = f"cogmoteGO cannot be reached ({error})."
        else:
            self._take(operator)

    def _take(self, operator: Operator) -> None:
        if operator.state == "signed_in":
            self._cogmote_source = CogmotePanelSource(self._operator_config, operator)
            self._note = ""
        else:
            self._cogmote_source = None
            if operator.error:
                self._note = f"The last sign-in ended: {operator.error}"

    @property
    def source(self) -> PanelSource:
        return (
            self._cogmote_source
            if self._cogmote_source is not None
            else self._local_source
        )

    @property
    def signed_in(self) -> bool:
        return self._cogmote_source is not None

    @property
    def saved(self) -> SavedToCogmote | SavedLocally:
        """Where the panels saved, once both of them continued."""
        if self._cogmote_source is None:
            return SavedLocally()
        return SavedToCogmote(self._cogmote_source.run_configuration)

    def status(self) -> str:
        if self._cogmote_source is not None:
            name = operator_name(self._cogmote_source.operator)
            return f"Signed in: {name}, connected to cogmote"
        return " ".join(
            part
            for part in ("Offline: the experiment's own files.", self._note)
            if part
        )

    def sign_in(self, parent: QWidget) -> None:
        dialog = SignInDialog(self._auth, parent)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.operator is not None:
            self._take(dialog.operator)

    def sign_out(self) -> None:
        try:
            self._auth.sign_out()
        except CogmoteError as error:
            raise PanelError(f"cannot sign out: {error}") from error
        self._cogmote_source = None
        self._note = ""


class SignInDialog(QDialog):
    """Start the operator's sign-in and wait until it is approved.

    Accepted means cogmoteGO holds a sign-in (:attr:`operator`). Cancel while
    waiting cancels the sign-in in cogmoteGO.
    """

    def __init__(self, auth: OperatorAuth, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Sign in")
        self._auth = auth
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
        self._poll.setInterval(POLL_MS)
        self._poll.timeout.connect(self.refresh)
        self.button_retry.clicked.connect(self.start)
        self.button_cancel.clicked.connect(self.reject)

        self.start()

    def start(self) -> None:
        """Start a sign-in in cogmoteGO and show its code."""
        self.label_error.clear()
        self.button_retry.hide()
        try:
            self._auth.sign_in()
        except CogmoteError as error:
            self._failed(f"cannot start the sign-in: {error}")
            return
        self.refresh()

    def refresh(self) -> None:
        """Show the sign-in as cogmoteGO has it now; accept once it is approved."""
        try:
            operator = self._auth.operator()
        except CogmoteError as error:
            self._failed(f"cannot ask cogmoteGO about the sign-in: {error}")
            return
        if operator.state == "signed_in":
            self.operator = operator
            self.accept()
            return
        if operator.state == "pending" and operator.pending is not None:
            grant = operator.pending
            url = grant.verification_uri_complete or grant.verification_uri
            self.label_code.setText(
                f"Scan the code with your phone, or open <a href='{grant.verification_uri}'>"
                f"{grant.verification_uri}</a> and enter <b>{grant.user_code}</b>."
            )
            self.label_qr.setPixmap(_qr_code(url))
            self.label_qr.show()
            self._poll.start()
            return
        self._failed(f"the sign-in ended: {operator.error or 'no reason given'}")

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
                self._auth.sign_out()
            except CogmoteError as error:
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
    with OperatorAuth() as auth, OperatorConfig() as operator_config:
        rig = CogmoteRig(auth, operator_config)
        if not run_wizard(scene_manager, rig):
            return None
        return rig.saved
