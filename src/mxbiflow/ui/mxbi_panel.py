from typing import ClassVar

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QShowEvent
from PySide6.QtWidgets import (
    QDialog,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QVBoxLayout,
    QWidget,
)

from mxbiflow.driver import MXBIModel
from mxbiflow.driver.detector import DetectorEnum, DetectorModel
from mxbiflow.driver.rewarder import RewarderEnum, RewarderModel

from ..core.config_store import ConfigStore
from ..core.path import get_mxbi_panel_config_path
from ..models.panel import MXBIPanelConfig
from .components.baseconfig import BaseConfig
from .components.countdown import AutoAcceptCountdown
from .components.device_card import (
    BeambreakDetectorCard,
    FusionDetectorCard,
    MockDetectorCard,
    MockRewarderCard,
    RFIDDetectorCard,
    RPIGpioPumpCard,
)
from .components.devices import Devices
from .components.fit_screen import ContentScrollArea, fit_to_screen
from .panel_source import LocalPanelSource, PanelError, PanelSource, Rig

ERROR_STYLE = "color: #F44336;"
DEVICE_CHECK_MS = 1000


class MXBIPanel(QDialog):
    """The device panel, the wizard's first: the rig hardware.

    With a ``rig`` it lets the operator sign in and out and uses the rig's source,
    without one ``~/.config/mxbi/hardware.json``.
    """

    _REWARDER_CARD_FACTORIES: ClassVar[dict[str, type[QWidget]]] = {
        RewarderEnum.RPI_GPIO: RPIGpioPumpCard,
        RewarderEnum.MOCK: MockRewarderCard,
    }
    _DETECTOR_CARD_FACTORIES: ClassVar[dict[str, type[QWidget]]] = {
        DetectorEnum.RFID_CONTINUOUS: RFIDDetectorCard,
        DetectorEnum.BEAMBREAK_CONTINUOUS: BeambreakDetectorCard,
        DetectorEnum.FUSION_CONTINUOUS: FusionDetectorCard,
        DetectorEnum.MOCK: MockDetectorCard,
    }

    def __init__(
        self, rig: Rig | None = None, *, source: LocalPanelSource | None = None
    ) -> None:
        super().__init__()
        self._rig = rig
        self._local = (source or LocalPanelSource()) if rig is None else None
        self._panel_config = ConfigStore(get_mxbi_panel_config_path(), MXBIPanelConfig)
        self._config: MXBIModel | None = None
        self._editable = False
        # A countdown that a missing device stopped, to start again once it is there.
        self._countdown_waits = False
        self._device_timer = QTimer(self)
        self._device_timer.setInterval(DEVICE_CHECK_MS)

        self._build_ui()
        self.base_config.load_auto_accept_timeout(
            self._panel_config.value.auto_accept_timeout_seconds
        )
        self._load_hardware()
        self._bind_events()

    @property
    def source(self) -> PanelSource:
        if self._rig is not None:
            return self._rig.source
        assert self._local is not None
        return self._local

    def _build_ui(self) -> None:
        self.setWindowTitle("MXBI Configuration Panel")

        self._layout_main = QVBoxLayout(self)

        # One line, so the panel fits the rig's 1024x600 screen.
        self.group_operator = QWidget(self)
        operator_layout = QHBoxLayout(self.group_operator)
        operator_layout.setContentsMargins(0, 0, 0, 0)
        self.label_operator = QLabel(self.group_operator, wordWrap=True)
        operator_layout.addWidget(self.label_operator, 1)
        self.button_sign_in = QPushButton("Sign in", self.group_operator)
        self.button_sign_out = QPushButton("Sign out", self.group_operator)
        operator_layout.addWidget(self.button_sign_in)
        operator_layout.addWidget(self.button_sign_out)
        self._layout_main.addWidget(self.group_operator)
        self.group_operator.setVisible(self._rig is not None)

        # The groups scroll when the screen is too small for them.
        content = QWidget(self)
        self._layout_content = QVBoxLayout(content)
        self._layout_content.setContentsMargins(0, 0, 0, 0)
        self.base_config = BaseConfig(content)
        self._layout_content.addWidget(self.base_config)
        self._build_device_groups()
        self._layout_content.addStretch(1)
        self._layout_main.addWidget(ContentScrollArea(content, self), 1)
        self.label_error = QLabel(self, wordWrap=True)
        self.label_error.setStyleSheet(ERROR_STYLE)
        self._layout_main.addWidget(self.label_error)
        self.label_devices = QLabel(self, wordWrap=True)
        self.label_devices.setStyleSheet(ERROR_STYLE)
        self._layout_main.addWidget(self.label_devices)
        self._layout_main.addLayout(self._build_buttons_layout())

    def _build_device_groups(self) -> None:
        self.rewarders_group = Devices[RewarderModel](
            self,
            "Rewarders",
            action_label="Add Rewarder",
            device_types=list(RewarderEnum),
            dialog_title="Add rewarder",
            label="rewarder type:",
            card_factories=self._REWARDER_CARD_FACTORIES,
            columns=4,
        )
        self._layout_content.addWidget(self.rewarders_group)

        self.detectors_group = Devices[DetectorModel](
            self,
            "Detectors",
            action_label="Add Detector",
            device_types=list(DetectorEnum),
            dialog_title="Add detector",
            label="detector type:",
            card_factories=self._DETECTOR_CARD_FACTORIES,
            columns=4,
        )
        self._layout_content.addWidget(self.detectors_group)

    def _build_buttons_layout(self) -> QGridLayout:
        layout = QGridLayout()

        self._countdown = AutoAcceptCountdown(self)
        self.cancel_button = QPushButton("Cancel")
        self.save_button = QPushButton("Save")
        self.continue_button = QPushButton("Continue")

        layout.addWidget(self._countdown, 0, 2, alignment=Qt.AlignmentFlag.AlignRight)
        layout.addWidget(self.cancel_button, 1, 0)
        layout.addWidget(self.save_button, 1, 1)
        layout.addWidget(self.continue_button, 1, 2)

        return layout

    def _load_hardware(self) -> None:
        """Show the source's hardware; a source that cannot load it blocks saving."""
        source = self.source
        self.label_error.setText(source.read_only)
        self.rewarders_group.clear()
        self.detectors_group.clear()
        try:
            self._config = source.hardware()
        except PanelError as error:
            self._config = None
            self.label_error.setText(str(error))
        else:
            self.base_config.load_from_model(self._config)
            self.rewarders_group.load_models(self._config.rewarders)
            self.detectors_group.load_models(self._config.detectors)
        if self._rig is not None:
            self.label_operator.setText(self._rig.status())
            self.button_sign_in.setEnabled(self._rig.can_sign_in)
            self.button_sign_in.setVisible(not self._rig.signed_in)
            self.button_sign_out.setVisible(self._rig.signed_in)
        self._editable = self._config is not None and not source.read_only
        self.save_button.setEnabled(self._editable)
        self._check_devices()

    def _check_devices(self) -> None:
        """Refuse to continue while an enabled device is missing."""
        problems = self.rewarders_group.problems() + self.detectors_group.problems()
        self.label_devices.setText("\n".join(problems))
        self.label_devices.setVisible(bool(problems))
        self.continue_button.setEnabled(self._editable and not problems)
        if problems and self._countdown.is_active():
            self._countdown.stop()
            self._countdown.hide()
            self._countdown_waits = True
        elif self._countdown_waits and self.continue_button.isEnabled():
            self._start_auto_accept_countdown()

    def _stop_countdown(self) -> None:
        self._countdown.stop()
        self._countdown_waits = False

    def _collect_result(self) -> MXBIModel:
        assert self._config is not None
        config = self._config.model_copy(deep=True)
        self.base_config.apply_to_model(config)
        config.rewarders = self.rewarders_group.results()
        config.detectors = self.detectors_group.results()
        return config

    def _on_save(self) -> bool:
        """Save the hardware, or say why it cannot be saved."""
        if self._config is None or self.source.read_only:
            return False
        config = self._collect_result()
        try:
            self.source.save_hardware(config)
        except PanelError as error:
            # The operator reads why before anything is saved again.
            self._stop_countdown()
            if error.reloaded:
                self._load_hardware()
            self.label_error.setText(str(error))
            return False
        self._config = config
        self.label_error.clear()
        self._save_panel_config()
        return True

    def _on_continue(self) -> None:
        self._check_devices()
        if self.continue_button.isEnabled() and self._on_save():
            self.accept()

    def _on_sign_in(self) -> None:
        assert self._rig is not None
        self._stop_countdown()
        self._rig.sign_in(self)
        self._load_hardware()

    def _on_sign_out(self) -> None:
        assert self._rig is not None
        self._stop_countdown()
        try:
            self._rig.sign_out()
        except PanelError as error:
            self._load_hardware()
            self.label_error.setText(str(error))
            return
        self._load_hardware()

    def _save_panel_config(self) -> None:
        self._panel_config.value.auto_accept_timeout_seconds = (
            self.base_config.auto_accept_timeout
        )
        self._panel_config.save()

    def _start_auto_accept_countdown(self) -> None:
        self._countdown_waits = False
        self._countdown.start(self._panel_config.value.auto_accept_timeout_seconds)

    def _bind_events(self) -> None:
        self.cancel_button.clicked.connect(self._on_cancel)
        self.save_button.clicked.connect(self._on_save)
        self.continue_button.clicked.connect(self._on_continue)
        self.button_sign_in.clicked.connect(self._on_sign_in)
        self.button_sign_out.clicked.connect(self._on_sign_out)
        self._countdown.timeout.connect(self._on_continue)
        self._device_timer.timeout.connect(self._check_devices)

    def _on_cancel(self) -> None:
        self.reject()

    def showEvent(self, event: QShowEvent) -> None:
        super().showEvent(event)
        fit_to_screen(self)
        # A panel that cannot continue does not count down to it.
        if self._editable:
            self._start_auto_accept_countdown()
            self._check_devices()
        self._device_timer.start()

    def done(self, result: int) -> None:
        self._device_timer.stop()
        self._stop_countdown()
        super().done(result)
