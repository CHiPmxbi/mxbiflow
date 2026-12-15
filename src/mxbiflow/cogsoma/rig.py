"""A run started by hand at the rig: offline, or connected once the operator signs in (#318).

The wizard's device and experiment panels open offline, on the experiment's own
files. The device panel's Sign in opens :class:`SignInDialog`: cogmoteGO runs
the operator's CogID sign-in and keeps the tokens, and the dialog shows its
code and URL, as text and as a QR code. Signed in, both panels read the device's
configuration from cogmote and save it there as the operator
(:class:`CogmotePanelSource`), and the run is a run from cogmote. A sign-in
cogmoteGO already holds when the panels open counts: whoever does not want it
signs out.

Every save, also one with no change, makes the operator the one cogmote creates
the run's CogMatrix session for, so the person signed in when the run starts is
its operator and experimenter.
"""

import io
from collections.abc import Mapping, Sequence
from dataclasses import dataclass
from typing import Any

import httpx
import segno
from pymotego import Client, Operator, SubjectCandidate
from pymotego import SubjectConfig as SavedConfig
from pymotego.errors import CogmoteError, ProblemError
from PySide6.QtCore import QTimer
from PySide6.QtGui import QPixmap
from PySide6.QtWidgets import QDialog, QLabel, QPushButton, QVBoxLayout, QWidget

from ..driver import MXBIModel
from ..infra.hardware_config import HardwareConfigError
from ..models.session import SessionConfig
from ..scene import SceneManager
from ..ui.components.animal import AnimalOption
from ..ui.panel_source import LocalPanelSource, PanelError, PanelSource
from ..ui.wizard import run_wizard
from ..utils.logger import logger
from .config.cogmote_config import (
    CogmoteConfigError,
    DeviceConfig,
    experiment_config,
    session_config_from_experiment,
)
from .config.hardware_config import cogmote_hardware_config
from .dto.cogmote import ExperimentConfig, ExperimentParameters, SubjectConfig

POLL_MS = 2000
"""How often the sign-in dialog asks cogmoteGO about a pending sign-in."""

ERROR_STYLE = "color: #F44336;"

CONTROL_LEVELS = ("control", "manage")
"""Access to the device in cogmote that saves the panels and starts a run."""

_REQUEST_ERRORS = (CogmoteError, httpx.HTTPError)


@dataclass(frozen=True)
class SavedToCogmote:
    """The panels were saved to cogmote; the run uses the configuration it answered with."""

    device_config: DeviceConfig


@dataclass(frozen=True)
class SavedLocally:
    """The panels were saved to the experiment's own files."""


def operator_name(operator: Operator) -> str:
    """The operator's name for people: the name, else the email, else the CogID subject."""
    return operator.name or operator.email or operator.subject or "unknown"


class CogmotePanelSource:
    """The device configuration in cogmote, saved as the signed-in operator.

    The panels load the current configuration (``GET /rig``) and save it whole
    with one request (``PUT /rig``): the hardware preset, the run settings and
    the subjects, or nothing. The experimenter is the operator. Animals that
    may take part are the configuration's subjects and CogMatrix's subjects
    from cogmote's search.
    """

    def __init__(
        self, client: Client, operator: Operator, stages: Sequence[str]
    ) -> None:
        self._client = client
        self._operator = operator
        self._stages = stages
        self._config: DeviceConfig | None = None
        self._saved: DeviceConfig | None = None
        self._options: tuple[AnimalOption, ...] | None = None
        self._subject_ids: dict[str, str] = {}
        """Per offered animal name, its CogMatrix subject ID."""
        self._notice = ""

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
    def saved(self) -> DeviceConfig:
        """The configuration after the last save, which the run starts from."""
        assert self._saved is not None, "the panels continued without a save"
        return self._saved

    def _device_config(self) -> DeviceConfig:
        if self._config is None:
            try:
                self._config = self._client.get_rig()
            except _REQUEST_ERRORS as error:
                raise PanelError(
                    f"cannot read the cogmote configuration: {error}"
                ) from error
        return self._config

    def _experiment(self) -> ExperimentConfig:
        try:
            return experiment_config(self._device_config())
        except CogmoteConfigError as error:
            raise PanelError(str(error)) from error

    def hardware(self) -> MXBIModel:
        try:
            return cogmote_hardware_config(self._device_config())
        except HardwareConfigError as error:
            raise PanelError(str(error)) from error

    def save_hardware(self, hardware: MXBIModel) -> None:
        experiment = self._experiment()
        self._save(
            settings=_settings(experiment, experiment.parameters),
            subjects={s.id: _saved(s.config) for s in experiment.subjects},
            hardware=hardware.model_dump(mode="json"),
        )

    def experimenters(self) -> list[str]:
        return [operator_name(self._operator)]

    def session(self) -> SessionConfig:
        try:
            config = session_config_from_experiment(
                self._experiment(), stages=self._stages
            )
        except CogmoteConfigError as error:
            raise PanelError(str(error)) from error
        return config.model_copy(update={"experimenter": operator_name(self._operator)})

    def animals(self) -> tuple[AnimalOption, ...]:
        """The configuration's subjects, then CogMatrix's that may be added.

        A subject without exactly one RFID tag, or named like another, is not
        offered; the notice says so.
        """
        if self._options is None:
            self._notice = ""
            subjects = [
                (s.id, s.name, s.rfid_tags) for s in self._experiment().subjects
            ]
            candidates = [(c.id, c.name, c.rfid_tags) for c in self._candidates()]
            options: dict[str, AnimalOption] = {}
            ids: dict[str, str] = {}
            skipped: list[str] = []
            for id, name, tags in subjects + candidates:
                if ids.get(name, id) != id:
                    skipped.append(f"several CogMatrix subjects are named {name}")
                elif len(tags) != 1:
                    skipped.append(
                        f"{name} has {len(tags)} RFID tags in CogMatrix; an MXBI "
                        "animal needs exactly one"
                    )
                elif name not in ids:
                    ids[name] = id
                    options[name] = AnimalOption(name, tags[0])
            self._subject_ids = ids
            self._options = tuple(options.values())
            if skipped:
                not_offered = f"Not offered: {'; '.join(skipped)}."
                self._notice = f"{self._notice} {not_offered}".strip()
        return self._options

    def _candidates(self) -> tuple[SubjectCandidate, ...]:
        """CogMatrix's subjects the operator may add; why there are none goes to the notice."""
        try:
            return self._client.search_subjects()
        except ProblemError as error:
            if error.code == "cogid_sign_in_required":
                self._notice = (
                    "To add other animals, sign in to cogmote in a browser once. "
                    "The animals already configured can still be changed."
                )
            else:
                self._notice = f"cannot list other animals to add: {error}"
        except _REQUEST_ERRORS as error:
            self._notice = f"cannot list other animals to add: {error}"
        return ()

    def save_session(self, config: SessionConfig) -> None:
        experiment = self._experiment()
        self.animals()
        subjects: dict[str, SavedConfig] = {}
        for animal in config.animals:
            id = self._subject_ids.get(animal.name)
            if id is None:
                raise PanelError(
                    f"{animal.name} is not offered by {self.animals_origin}"
                )
            if id in subjects:
                raise PanelError(f"{animal.name} is on more than one card")
            subjects[id] = SavedConfig(
                stage=animal.stage, level=animal.level, stages=animal.stages
            )
        parameters = ExperimentParameters(
            reward_type=config.reward_type,
            default_scene=config.default_scene,
            fault_fallback=config.fault_fallback,
            unknown_animal_as=config.unknown_animal_as,
            fullscreen=config.fullscreen,
            hide_cursor=config.hide_cursor,
            send_email=config.send_email,
            note=config.note,
        )
        self._save(settings=_settings(experiment, parameters), subjects=subjects)

    def _save(
        self,
        *,
        settings: dict[str, Any],
        subjects: Mapping[str, SavedConfig],
        hardware: dict[str, Any] | None = None,
    ) -> None:
        revision = self._device_config().get("revision")
        if not isinstance(revision, str) or not revision:
            raise PanelError("not saved: the cogmote configuration carries no revision")
        try:
            self._config = self._saved = self._client.save_rig(
                revision=revision,
                settings=settings,
                subjects=subjects,
                hardware=hardware,
            )
        except ProblemError as error:
            raise self._refused(error) from error
        except _REQUEST_ERRORS as error:
            raise PanelError(f"not saved: cannot reach cogmoteGO: {error}") from error
        self._options = None

    def _refused(self, error: ProblemError) -> PanelError:
        """Why cogmote did not save, for the operator; the configuration reloads when stale."""
        if error.code == "revision_stale":
            self._config = None
            self._options = None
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


def _settings(
    experiment: ExperimentConfig, parameters: ExperimentParameters
) -> dict[str, Any]:
    """The run settings cogmote saves: no protocol, repository, subjects or name."""
    return {
        "parameters": parameters.model_dump(mode="json"),
        "recording": experiment.recording.model_dump(mode="json"),
        "stages": experiment.stages,
    }


def _saved(config: SubjectConfig) -> SavedConfig:
    return SavedConfig(stage=config.stage, level=config.level, stages=config.stages)


class CogmoteRig:
    """The operator's sign-in at the rig, through cogmoteGO.

    Signed in, the panels use :class:`CogmotePanelSource`; otherwise the
    experiment's own files. When cogmoteGO cannot be reached the panels are
    offline and say why.
    """

    def __init__(self, client: Client, *, stages: Sequence[str]) -> None:
        self._client = client
        self._stages = stages
        self._local = LocalPanelSource()
        self._cogmote: CogmotePanelSource | None = None
        self._operator: Operator | None = None
        self._note = ""
        try:
            operator = client.operator()
        except _REQUEST_ERRORS as error:
            self._note = f"cogmoteGO cannot be reached ({error})."
        else:
            self._take(operator)

    def _take(self, operator: Operator) -> None:
        if operator.state == "signed_in":
            self._operator = operator
            self._cogmote = CogmotePanelSource(self._client, operator, self._stages)
            self._note = ""
        else:
            self._operator = None
            self._cogmote = None
            if operator.error:
                self._note = f"The last sign-in ended: {operator.error}"

    @property
    def source(self) -> PanelSource:
        return self._cogmote if self._cogmote is not None else self._local

    @property
    def signed_in(self) -> bool:
        return self._cogmote is not None

    @property
    def saved(self) -> SavedToCogmote | SavedLocally:
        """Where the panels saved, once both of them continued."""
        if self._cogmote is None:
            return SavedLocally()
        return SavedToCogmote(self._cogmote.saved)

    def status(self) -> str:
        if self._operator is not None:
            name = operator_name(self._operator)
            return f"Signed in: {name}, connected to cogmote"
        return " ".join(
            part
            for part in ("Offline: the experiment's own files.", self._note)
            if part
        )

    def sign_in(self, parent: QWidget) -> None:
        dialog = SignInDialog(self._client, parent)
        if dialog.exec() == QDialog.DialogCode.Accepted and dialog.operator is not None:
            self._take(dialog.operator)

    def sign_out(self) -> None:
        try:
            self._client.operator_sign_out()
        except _REQUEST_ERRORS as error:
            raise PanelError(f"cannot sign out: {error}") from error
        self._operator = None
        self._cogmote = None
        self._note = ""


class SignInDialog(QDialog):
    """Start the operator's sign-in and wait until it is approved.

    Accepted means cogmoteGO holds a sign-in (:attr:`operator`). Cancel while
    waiting cancels the sign-in in cogmoteGO.
    """

    def __init__(self, client: Client, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setWindowTitle("Sign in")
        self._client = client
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
            self._client.operator_sign_in()
        except _REQUEST_ERRORS as error:
            self._failed(f"cannot start the sign-in: {error}")
            return
        self.refresh()

    def refresh(self) -> None:
        """Show the sign-in as cogmoteGO has it now; accept once it is approved."""
        try:
            operator = self._client.operator()
        except _REQUEST_ERRORS as error:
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
                self._client.operator_sign_out()
            except _REQUEST_ERRORS as error:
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
    with Client() as client:
        rig = CogmoteRig(client, stages=list(scene_manager.scenes))
        if not run_wizard(scene_manager, rig):
            return None
        return rig.saved
