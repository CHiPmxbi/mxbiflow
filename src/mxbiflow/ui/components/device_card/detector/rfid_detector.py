from PySide6.QtWidgets import (
    QComboBox,
    QLabel,
    QLineEdit,
)

from mxbiflow.driver.detector import RFIDContinuousDetectorModel

from .....utils.serial import get_baudrates
from ..device_card import DeviceCard
from .port_combo import PortCombo


class RFIDDetectorCard(DeviceCard[RFIDContinuousDetectorModel]):
    def __init__(self) -> None:
        super().__init__()
        self.set_title("Single RFID Detector")

        lable_port = QLabel("Port:")
        self.combo_port = PortCombo()
        self.layout_config.addRow(lable_port, self.combo_port)

        lable_baudrate = QLabel("Baudrate:")
        self.combo_baudrate = QComboBox()
        for text, value in get_baudrates():
            self.combo_baudrate.addItem(text, value)
        self.layout_config.addRow(lable_baudrate, self.combo_baudrate)

        label_poll_interval = QLabel("Poll Interval:")
        self._line_poll_interval = QLineEdit()
        self._line_poll_interval.setPlaceholderText("Poll Interval (s)")
        self.layout_config.addRow(label_poll_interval, self._line_poll_interval)

        label_max_tag_age = QLabel("Max Tag Age:")
        self._line_max_tag_age = QLineEdit()
        self._line_max_tag_age.setPlaceholderText("Max Tag Age (s)")
        self.layout_config.addRow(label_max_tag_age, self._line_max_tag_age)

    def load_config(self, model: RFIDContinuousDetectorModel) -> None:
        self.checkbox_enabled.setChecked(model.enabled)
        self.line_device_id.setText(str(model.id))
        self.combo_port.select(model.port)
        self.combo_baudrate.setCurrentText(str(model.baudrate))
        self._line_poll_interval.setText(str(model.poll_interval))
        self._line_max_tag_age.setText(str(model.max_tag_age_seconds))

    def problem(self) -> str:
        return self.combo_port.problem()

    @property
    def result(self) -> RFIDContinuousDetectorModel:
        return RFIDContinuousDetectorModel(
            enabled=self.checkbox_enabled.isChecked(),
            id=int(self.line_device_id.text()),
            port=self.combo_port.port,
            baudrate=int(self.combo_baudrate.currentText()),
            poll_interval=float(self._line_poll_interval.text()),
            max_tag_age_seconds=float(self._line_max_tag_age.text()),
        )
