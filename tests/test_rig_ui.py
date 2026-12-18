"""The wizard's panels signed in at the rig, against a fake cogmoteGO."""

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch
from uuid import UUID

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import httpx
from cogmatrix import DeviceAPIError, DeviceSubject, DeviceSubjectIdentifier
from pymotego import OperatorAuth, OperatorConfig
from PySide6.QtWidgets import QApplication, QDialog

from mxbiflow.cogsoma.dto.remote import RemoteSessionConfig
from mxbiflow.cogsoma.rig import CogmoteRig, SavedLocally, SavedToCogmote, SignInDialog
from mxbiflow.core.path import get_database_path, get_run_config_path, set_base_path
from mxbiflow.models.session import SessionConfig
from mxbiflow.ui.components.animal import AnimalCard
from mxbiflow.ui.experiment_panel import ExperimentPanel
from mxbiflow.ui.mxbi_panel import MXBIPanel

STAGES = ["idle", "train"]
TABLES = {"idle": {"default": [0]}, "train": {"default": [1, 2, 3]}}
GRANT = {
    "user_code": "ABCD-EFGH",
    "verification_uri": "https://id.example/device",
    "verification_uri_complete": "https://id.example/device?code=ABCD-EFGH",
    "expires_at": "2026-12-15T00:00:00Z",
}
ADA = {"state": "signed_in", "subject": "u1", "name": "Ada", "level": "control"}
HARDWARE = {
    "screen_size": [1024, 600],
    "rewarders": [{"type": "mock", "enabled": True}],
    "detectors": [{"type": "mock", "enabled": True}],
}


def subject(id: str, name: str, tag: str, stage: str, level: int) -> dict[str, Any]:
    return {
        "id": id,
        "name": name,
        "rfid_tag": tag,
        "config": {"stage": stage, "level": level, "stages": {"train": {"x": 1}}},
    }


def operator_config_answer() -> dict[str, Any]:
    return {
        "revision": "r1",
        "experiment": "task",
        "configuration": {
            "experiment_config": {
                "session": {
                    "experimenter": "Bob",
                    "subjects": [
                        subject(
                            "00000000-0000-4000-8000-000000000001",
                            "Mira",
                            "t1",
                            "train",
                            2,
                        ),
                        subject(
                            "00000000-0000-4000-8000-000000000002",
                            "Nico",
                            "t2",
                            "idle",
                            0,
                        ),
                    ],
                    "unknown_animal_as": "Mira",
                    "note": "keep me",
                    "max_fps": 45,
                    "stage_configs": {"train": {"x": 0}},
                    "stage_order": ["idle", "train"],
                },
                "hardware": HARDWARE,
            },
            "cogsoma_config": {
                "cogmote": {
                    "configuration_id": "c1",
                    "revision": "r1",
                    "device_name": "rig-1",
                },
                "cogmatrix": {
                    "protocol": {
                        "id": "00000000-0000-4000-8000-000000000011",
                        "name": "P",
                    },
                    "repository": {
                        "id": "00000000-0000-4000-8000-000000000012",
                        "name": "R",
                    },
                },
                "camera": {"capture_latency_ms": 40},
            },
        },
    }


OLI = DeviceSubject(
    id=UUID("00000000-0000-4000-8000-000000000003"),
    name="Oli",
    identifiers=[DeviceSubjectIdentifier(scheme="rfid", value="t3")],
)
PAX = DeviceSubject(
    id=UUID("00000000-0000-4000-8000-000000000004"),
    name="Pax",
    identifiers=[
        DeviceSubjectIdentifier(scheme="rfid", value="t4"),
        DeviceSubjectIdentifier(scheme="rfid", value="t5"),
    ],
)


def problem(status: int, code: str | None = None) -> httpx.Response:
    body: dict[str, Any] = {"type": "about:blank", "title": "Refused", "detail": "no"}
    if code is not None:
        body["code"] = code
    return httpx.Response(
        status, json=body, headers={"content-type": "application/problem+json"}
    )


class FakeCogmoteGO:
    """cogmoteGO's operator and rig routes, in memory."""

    def __init__(self) -> None:
        self.operator: dict[str, Any] = {"state": "signed_out"}
        self.config = operator_config_answer()
        self.save_refusal: httpx.Response | None = None
        self.saved: list[dict[str, Any]] = []
        self.signed_out = 0

    def approve(self) -> None:
        self.operator = dict(ADA)

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api")
        match request.method, path:
            case "GET", "/operator":
                return httpx.Response(200, json=self.operator)
            case "POST", "/operator/sign-in":
                self.operator = {"state": "pending", "pending": GRANT}
                return httpx.Response(200, json=GRANT)
            case "DELETE", "/operator":
                self.signed_out += 1
                self.operator = {"state": "signed_out"}
                return httpx.Response(204)
            case "GET", "/operator/config":
                return httpx.Response(200, json=self.config)
            case "PUT", "/operator/config":
                if self.save_refusal is not None:
                    return self.save_refusal
                return self._save(json.loads(request.content))
            case _:
                return httpx.Response(404)

    def _save(self, body: dict[str, Any]) -> httpx.Response:
        if body["revision"] != self.config["revision"]:
            return problem(409, "revision_stale")
        self.saved.append(body)
        config = copy.deepcopy(self.config)
        configuration = config["configuration"]["experiment_config"]
        configuration["session"] = {**body["session"], "experimenter": "Ada"}
        if "hardware" in body:
            configuration["hardware"] = body["hardware"]
        config["revision"] = f"r{len(self.saved) + 1}"
        self.config = config
        return httpx.Response(200, json=config)


def offered(panel: ExperimentPanel) -> list[str]:
    """The animals an animal card offers."""
    combo = panel.group_scene.combo_unknown_animal_as
    return [combo.itemText(i) for i in range(combo.count())]


class Panels(unittest.TestCase):
    application: QApplication

    @classmethod
    def setUpClass(cls) -> None:
        application = QApplication.instance()
        cls.application = (
            application if isinstance(application, QApplication) else QApplication([])
        )

    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        home = patch.dict(os.environ, {"HOME": directory.name})
        home.start()
        self.addCleanup(home.stop)
        set_base_path(Path(directory.name))
        self.fake = FakeCogmoteGO()
        cogmotego = httpx.MockTransport(self.fake.handle)
        self.auth = OperatorAuth(transport=cogmotego)
        self.operator_config = OperatorConfig(transport=cogmotego)
        self.scene_manager = Mock(stage_level_tables=TABLES)

    def rig(self) -> CogmoteRig:
        return CogmoteRig(self.auth, self.operator_config)

    def experiment_panel(self, rig: CogmoteRig) -> ExperimentPanel:
        panel = ExperimentPanel(self.scene_manager, rig)
        self.addCleanup(panel.close)
        return panel


class SignInTests(Panels):
    def test_the_panels_open_offline_on_the_experiment_files(self) -> None:
        rig = self.rig()
        panel = MXBIPanel(rig)

        self.assertFalse(rig.signed_in)
        self.assertIn("Offline", panel.label_operator.text())
        self.assertFalse(panel.button_sign_in.isHidden())
        self.assertTrue(panel.button_sign_out.isHidden())
        panel.continue_button.click()
        self.assertTrue(get_run_config_path().exists())
        self.assertEqual(self.fake.saved, [])

    def test_a_held_sign_in_opens_connected(self) -> None:
        self.fake.approve()
        rig = self.rig()
        panel = MXBIPanel(rig)

        self.assertTrue(rig.signed_in)
        self.assertIn("Signed in: Ada", panel.label_operator.text())
        self.assertFalse(panel.button_sign_out.isHidden())
        self.assertEqual(panel.rewarders_group.results()[0].type, "mock")

    def test_an_ended_sign_in_says_why(self) -> None:
        self.fake.operator = {"state": "signed_out", "error": "invalid_grant"}

        self.assertIn("invalid_grant", self.rig().status())

    def test_an_unreachable_cogmotego_leaves_the_panels_offline_and_says_so(
        self,
    ) -> None:
        def refuse(request: httpx.Request) -> httpx.Response:
            raise httpx.ConnectError("refused", request=request)

        cogmotego = httpx.MockTransport(refuse)
        rig = CogmoteRig(
            OperatorAuth(transport=cogmotego), OperatorConfig(transport=cogmotego)
        )

        self.assertFalse(rig.signed_in)
        self.assertIn("cannot be reached", rig.status())

    def test_the_dialog_shows_the_code_and_accepts_once_approved(self) -> None:
        dialog = SignInDialog(self.auth)

        self.assertIn("ABCD-EFGH", dialog.label_code.text())
        self.assertFalse(dialog.label_qr.pixmap().isNull())
        self.fake.approve()
        dialog.refresh()

        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        assert dialog.operator is not None
        self.assertEqual(dialog.operator.name, "Ada")

    def test_cancelling_the_dialog_cancels_the_pending_sign_in(self) -> None:
        dialog = SignInDialog(self.auth)
        dialog.button_cancel.click()

        self.assertEqual(self.fake.signed_out, 1)

    def test_an_ended_sign_in_in_the_dialog_offers_another(self) -> None:
        dialog = SignInDialog(self.auth)
        self.fake.operator = {"state": "signed_out", "error": "expired_token"}
        dialog.refresh()

        self.assertIn("expired_token", dialog.label_error.text())
        self.assertFalse(dialog.button_retry.isHidden())

    def test_signing_in_on_the_device_panel_switches_it_to_cogmote(self) -> None:
        rig = self.rig()
        panel = MXBIPanel(rig)
        self.addCleanup(panel.close)

        def approve(dialog: SignInDialog) -> int:
            self.fake.approve()
            dialog.refresh()
            return dialog.result()

        original = SignInDialog.exec
        SignInDialog.exec = approve  # type: ignore[method-assign]
        self.addCleanup(setattr, SignInDialog, "exec", original)
        panel.button_sign_in.click()

        self.assertTrue(rig.signed_in)
        self.assertIn("Signed in: Ada", panel.label_operator.text())

    def test_signing_out_goes_back_to_the_files(self) -> None:
        self.fake.approve()
        rig = self.rig()
        panel = MXBIPanel(rig)
        panel.button_sign_out.click()

        self.assertFalse(rig.signed_in)
        self.assertEqual(self.fake.signed_out, 1)
        self.assertIn("Offline", panel.label_operator.text())


class ConnectedPanelTests(Panels):
    def setUp(self) -> None:
        super().setUp()
        self.fake.approve()

    def test_the_device_panel_saves_the_hardware_with_everything_else(self) -> None:
        panel = MXBIPanel(self.rig())
        panel.continue_button.click()

        [body] = self.fake.saved
        self.assertEqual(body["revision"], "r1")
        self.assertEqual(body["hardware"]["rewarders"][0]["type"], "mock")
        self.assertEqual(
            [s["id"] for s in body["session"]["subjects"]],
            [
                "00000000-0000-4000-8000-000000000001",
                "00000000-0000-4000-8000-000000000002",
            ],
        )
        self.assertEqual(body["session"]["note"], "keep me")
        self.assertEqual(body["session"]["max_fps"], 45)
        self.assertFalse(get_run_config_path().exists())

    def test_the_experimenter_is_the_operator(self) -> None:
        panel = self.experiment_panel(self.rig())

        self.assertEqual(panel.combo_experimenter.currentText(), "Ada")
        self.assertIn("Signed in: Ada", panel.label_operator.text())

    def test_continue_saves_settings_and_subjects_even_unchanged(self) -> None:
        panel = self.experiment_panel(self.rig())
        panel.button_continue.click()

        [body] = self.fake.saved
        self.assertNotIn("hardware", body)
        self.assertEqual(
            body["session"],
            SessionConfig.model_validate(
                {
                    **operator_config_answer()["configuration"]["experiment_config"][
                        "session"
                    ],
                    "experimenter": "Ada",
                    "default_scene": "idle",
                    "fault_fallback": "idle",
                }
            ).model_dump(mode="json"),
        )
        self.assertEqual(panel.result(), QDialog.DialogCode.Accepted)

    def test_the_run_starts_from_the_configuration_of_the_last_save(self) -> None:
        rig = self.rig()
        device = MXBIPanel(rig)
        device.continue_button.click()
        experiment = self.experiment_panel(rig)
        experiment.button_continue.click()

        self.assertEqual(len(self.fake.saved), 2)
        saved = RemoteSessionConfig.model_validate(self.fake.config["configuration"])
        self.assertEqual(rig.saved, SavedToCogmote(saved))

    def test_signed_out_the_run_starts_from_the_files(self) -> None:
        self.fake.operator = {"state": "signed_out"}

        self.assertEqual(self.rig().saved, SavedLocally())

    def with_cogmatrix(self, *candidates: DeviceSubject) -> Mock:
        """CogMatrix answers the rig's subject list with ``candidates``."""
        cogmatrix = self.fake.config["configuration"]["cogsoma_config"]["cogmatrix"]
        cogmatrix["url"] = "https://matrix.test/api/graphql"
        device_api = patch("mxbiflow.cogsoma.rig.DeviceAPI").start()
        self.addCleanup(patch.stopall)
        device_api.return_value.__enter__.return_value.list_subjects.return_value = (
            list(candidates)
        )
        return device_api

    def test_an_animal_found_in_cogmatrix_can_take_part(self) -> None:
        device_api = self.with_cogmatrix(OLI, PAX)
        panel = self.experiment_panel(self.rig())
        device_api.assert_called_once_with("https://matrix.test/api/graphql")
        self.assertEqual(offered(panel), ["Mira", "Nico", "Oli"])
        self.assertIn("Pax has 2 RFID tags", panel.label_notice.text())
        self.assertEqual(
            json.loads(get_database_path().read_text())["animals"],
            {"t1": "Mira", "t2": "Nico", "t3": "Oli"},
        )

        panel.group_animals._on_add_animal()  # pyright: ignore[reportPrivateUsage]
        item = panel.group_animals.layout_animals.itemAt(2)
        assert item is not None
        card = item.widget()
        assert isinstance(card, AnimalCard)
        card.combo_animal_name.setCurrentText("Oli")
        panel.button_continue.click()

        [body] = self.fake.saved
        self.assertEqual(
            [s["id"] for s in body["session"]["subjects"]],
            [
                "00000000-0000-4000-8000-000000000001",
                "00000000-0000-4000-8000-000000000002",
                str(OLI.id),
            ],
        )

    def test_a_refused_list_leaves_the_configured_animals_and_says_why(self) -> None:
        device_api = self.with_cogmatrix()
        list_subjects = device_api.return_value.__enter__.return_value.list_subjects
        list_subjects.side_effect = DeviceAPIError(403, "not a device")
        panel = self.experiment_panel(self.rig())

        self.assertEqual(offered(panel), ["Mira", "Nico"])
        self.assertIn("cannot list other animals", panel.label_notice.text())

    def test_the_configured_animals_are_offered_and_kept_offline(self) -> None:
        panel = self.experiment_panel(self.rig())

        self.assertEqual(offered(panel), ["Mira", "Nico"])
        self.assertIn(
            "added to the configuration in cogmote", panel.label_notice.text()
        )
        self.assertEqual(
            json.loads(get_database_path().read_text())["animals"],
            {"t1": "Mira", "t2": "Nico"},
        )

    def test_a_stale_revision_reloads_and_says_so(self) -> None:
        panel = self.experiment_panel(self.rig())
        self.fake.config = {**self.fake.config, "revision": "r9"}
        self.fake.config["configuration"]["experiment_config"]["session"]["note"] = (
            "edited on the web"
        )
        panel.button_continue.click()

        self.assertIn("changed in cogmote", panel.label_error.text())
        self.assertEqual(panel.line_notes.text(), "edited on the web")
        self.assertNotEqual(panel.result(), QDialog.DialogCode.Accepted)
        panel.button_continue.click()
        self.assertEqual(self.fake.saved[0]["revision"], "r9")

    def test_an_active_run_refuses_the_save_and_stops_the_countdown(self) -> None:
        self.fake.save_refusal = problem(409, "run_active")
        panel = self.experiment_panel(self.rig())
        countdown = panel._countdown  # pyright: ignore[reportPrivateUsage]
        panel.show()
        self.assertTrue(countdown.is_active())
        panel.button_continue.click()

        self.assertIn("a run is active", panel.label_error.text())
        self.assertFalse(countdown.is_active())
        self.assertNotEqual(panel.result(), QDialog.DialogCode.Accepted)

    def test_viewers_cannot_save_or_run(self) -> None:
        self.fake.operator = {**ADA, "level": "view"}
        rig = self.rig()
        device = MXBIPanel(rig)
        experiment = self.experiment_panel(rig)

        for panel, button in (
            (device, device.continue_button),
            (experiment, experiment.button_continue),
        ):
            self.assertFalse(button.isEnabled())
            self.assertIn("control is needed", panel.label_error.text())

    def test_a_configuration_without_hardware_blocks_the_device_panel(self) -> None:
        del self.fake.config["configuration"]["experiment_config"]["hardware"]
        panel = MXBIPanel(self.rig())

        self.assertRegex(panel.label_error.text(), "(?s)invalid.*hardware")
        self.assertFalse(panel.continue_button.isEnabled())

    def test_a_stage_the_experiment_lacks_blocks_the_experiment_panel(self) -> None:
        session = self.fake.config["configuration"]["experiment_config"]["session"]
        session["subjects"][0]["config"]["stage"] = "gone"
        panel = self.experiment_panel(self.rig())

        self.assertIn("unknown stages gone", panel.label_error.text())
        self.assertFalse(panel.button_continue.isEnabled())


if __name__ == "__main__":
    unittest.main()
