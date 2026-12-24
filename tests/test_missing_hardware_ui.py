# pyright: reportPrivateUsage=false
"""The device panel keeps a configured port or screen size it does not find."""

import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

from PySide6.QtWidgets import QApplication, QDialog

from mxbiflow.core.configuration import Configuration
from mxbiflow.core.path import (
    get_mxbi_panel_config_path,
    get_run_config_path,
    set_base_path,
)
from mxbiflow.driver import MXBIModel
from mxbiflow.driver.detector import (
    FusionContinuousDetectorModel,
    RFIDContinuousDetectorModel,
)
from mxbiflow.driver.screen import Screen
from mxbiflow.models.session_config import SessionConfig
from mxbiflow.ui import mxbi_panel
from mxbiflow.ui.mxbi_panel import MXBIPanel

READER = "/dev/ttyMissing0"
OTHER = "/dev/ttyOther0"


class MissingHardwareTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        cls.app = QApplication.instance() or QApplication([])

    def setUp(self) -> None:
        home = tempfile.TemporaryDirectory()
        self.addCleanup(home.cleanup)
        self.enterContext(patch.dict("os.environ", HOME=home.name))
        set_base_path(Path(home.name))
        self.ports = [OTHER]
        for target, replacement in (
            (
                "mxbiflow.ui.components.device_card.detector.port_combo.get_all_ports",
                lambda: list(self.ports),
            ),
            (
                "mxbiflow.ui.components.baseconfig.get_screen_size",
                lambda: [Screen(1024, 600), Screen(1920, 1080)],
            ),
        ):
            patcher = patch(target, replacement)
            patcher.start()
            self.addCleanup(patcher.stop)
        path = get_mxbi_panel_config_path()
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text('{"auto_accept_timeout_seconds": 10}')

    def panel(self, hardware: MXBIModel) -> MXBIPanel:
        from mxbiflow.core.hardware import read_hardware, save_hardware

        save_hardware(hardware, read_hardware(create=True)[1])
        Configuration(session=SessionConfig(), hardware=hardware).write(
            get_run_config_path()
        )
        panel = MXBIPanel()
        self.addCleanup(panel.close)
        return panel

    def saved(self) -> MXBIModel:
        return Configuration.read(get_run_config_path()).hardware

    def rfid(self, *, enabled: bool = True) -> MXBIModel:
        return MXBIModel(
            detectors=[RFIDContinuousDetectorModel(enabled=enabled, port=READER)]
        )

    def test_a_missing_port_is_kept_and_refused(self) -> None:
        for model in (RFIDContinuousDetectorModel, FusionContinuousDetectorModel):
            with self.subTest(model.__name__):
                hardware = MXBIModel(detectors=[model(enabled=True, port=READER)])
                panel = self.panel(hardware)
                panel.show()

                self.assertIn(f"{READER} not found", panel.label_devices.text())
                self.assertFalse(panel.continue_button.isEnabled())
                self.assertFalse(panel._countdown.is_active())
                panel.save_button.click()
                self.assertEqual(self.saved().detectors, hardware.detectors)
                panel._on_continue()
                self.assertNotEqual(panel.result(), QDialog.DialogCode.Accepted)

    def test_the_reader_coming_back_starts_the_countdown_again(self) -> None:
        with patch.object(mxbi_panel, "DEVICE_CHECK_MS", 1):
            panel = self.panel(self.rfid())
        panel.show()
        self.ports.append(READER)
        while not panel._countdown.is_active():
            self.app.processEvents()

        self.assertTrue(panel.continue_button.isEnabled())
        self.assertEqual(panel.label_devices.text(), "")
        self.assertEqual(panel._collect_result(), self.saved())

        self.ports.remove(READER)
        while panel._countdown.is_active():
            self.app.processEvents()
        self.assertFalse(panel.continue_button.isEnabled())

    def test_a_countdown_the_operator_stopped_stays_stopped(self) -> None:
        self.ports.append(READER)
        panel = self.panel(self.rfid())
        panel.show()
        panel._countdown.stop_button.click()
        self.ports.remove(READER)
        panel._check_devices()
        self.ports.append(READER)
        panel._check_devices()

        self.assertTrue(panel.continue_button.isEnabled())
        self.assertFalse(panel._countdown.is_active())

    def test_a_disabled_detector_does_not_block(self) -> None:
        panel = self.panel(self.rfid(enabled=False))
        panel.show()

        self.assertTrue(panel._countdown.is_active())
        panel.continue_button.click()
        self.assertEqual(panel.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(self.saved().detectors, self.rfid(enabled=False).detectors)

    def test_disabling_the_detector_lets_the_operator_continue(self) -> None:
        panel = self.panel(self.rfid())
        panel.detectors_group.cards[0].checkbox_enabled.setChecked(False)
        panel._check_devices()

        self.assertTrue(panel.continue_button.isEnabled())

    def test_a_port_that_exists_unlisted_is_not_missing(self) -> None:
        # /dev/serial/by-id/... is a link the port list does not have.
        hardware = MXBIModel(
            detectors=[
                RFIDContinuousDetectorModel(
                    enabled=True, port=str(get_mxbi_panel_config_path())
                )
            ]
        )
        panel = self.panel(hardware)

        self.assertTrue(panel.continue_button.isEnabled())
        self.assertEqual(panel._collect_result().detectors, hardware.detectors)

    def test_no_port_at_all_is_refused(self) -> None:
        self.ports.clear()
        panel = self.panel(MXBIModel())
        panel.detectors_group._add_device_card("rfid_continuous", model=None)
        panel.detectors_group.cards[0].checkbox_enabled.setChecked(True)
        panel._check_devices()

        self.assertIn("No serial port found", panel.label_devices.text())
        self.assertFalse(panel.continue_button.isEnabled())

    def test_an_unlisted_screen_size_is_kept_and_runs(self) -> None:
        panel = self.panel(MXBIModel(screen_size=(800, 480)))
        combo = panel.base_config._combo_screen

        self.assertEqual(combo.currentText(), "800 * 480 (missing)")
        self.assertNotEqual(combo.styleSheet(), "")
        panel.continue_button.click()
        self.assertEqual(panel.result(), QDialog.DialogCode.Accepted)
        self.assertEqual(self.saved().screen_size, (800, 480))

        combo.setCurrentIndex(0)
        self.assertEqual(combo.styleSheet(), "")


if __name__ == "__main__":
    unittest.main()
