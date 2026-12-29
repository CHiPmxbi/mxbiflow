"""The wizard's panels signed in at the rig, against a simulated cogmote."""

import copy
import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import MagicMock, Mock, patch
from uuid import UUID

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import httpx
from cogmote import RigClient, Subject
from PySide6.QtWidgets import QApplication, QDialog

from mxbiflow.cogsoma.rig import (
    CogmoteRig,
    SavedLocally,
    SavedToCogmote,
    SignInDialog,
    run_rig_wizard,
)
from mxbiflow.core.hardware import hardware_path
from mxbiflow.core.path import get_database_path, get_run_config_path, set_base_path
from mxbiflow.models.session_config import SessionConfig
from mxbiflow.ui.components.animal import AnimalCard
from mxbiflow.ui.experiment_panel import ExperimentPanel
from mxbiflow.ui.mxbi_panel import MXBIPanel

STAGES = ["idle", "train"]
TABLES = {"idle": {"default": []}, "train": {"default": [1, 2, 3]}}
ADA = {"id": "u1", "email": "ada@example.test", "name": "Ada", "level": "control"}
HARDWARE = {
    "screen_size": [1024, 600],
    "rewarders": [{"type": "mock", "enabled": True}],
    "detectors": [{"type": "mock", "enabled": True}],
}


def subject(
    id: str, name: str, tag: str, stage: str, level: int | None
) -> dict[str, Any]:
    return {
        "id": id,
        "name": name,
        "rfid_tag": tag,
        "config": {
            "stage": stage,
            "progress": None if level is None else {"level": level},
            "stages": {"train": {"x": 1}},
        },
    }


def operator_config_answer() -> dict[str, Any]:
    return {
        "revision": "r1",
        "experiment": "task",
        "configuration": {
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
                    None,
                ),
            ],
            "unknown_animal_as": "Mira",
            "note": "keep me",
            "max_fps": 45,
            "stage_configs": {"train": {"x": 0}},
            "stage_order": ["idle", "train"],
        },
    }


OLI = Subject(
    id=UUID("00000000-0000-4000-8000-000000000003"),
    name="Oli",
    rfid_tags=["t3"],
)
PAX = Subject(
    id=UUID("00000000-0000-4000-8000-000000000004"),
    name="Pax",
    rfid_tags=["t4", "t5"],
)


def problem(status: int, code: str | None = None) -> httpx.Response:
    body: dict[str, Any] = {"type": "about:blank", "title": "Refused", "detail": "no"}
    if code is not None:
        body["code"] = code
    return httpx.Response(
        status, json=body, headers={"content-type": "application/problem+json"}
    )


class FakeCogmote:
    def __init__(self) -> None:
        self.operator: dict[str, Any] = {}
        self.config = operator_config_answer()
        self.save_refusal: httpx.Response | None = None
        self.subjects = problem(403, "cogmatrix_not_connected")
        self.saved: list[dict[str, Any]] = []
        self.signed_out = 0
        self.revoked = True
        self.cli_offline = False
        self.children: list[MagicMock] = []
        self.unreachable = ""

    def approve(self) -> None:
        self.operator = dict(ADA)

    def spawn(self, args: list[str], **kwargs: Any) -> MagicMock:
        """One CLI pipe peer per sign-in. Exercise RigClient's actual JSON-RPC client."""
        assert args == [
            "cogsoma",
            "auth",
            "session",
            "--target",
            "https://controller.example",
            "--client-id",
            "public",
            "--scope",
            "cogmote",
        ]
        child = MagicMock()
        self.children.append(child)

        def respond(line: bytes) -> int:
            request = json.loads(line)
            assert request["jsonrpc"] == "2.0"
            assert request["id"] == child.stdin.write.call_count
            reply: dict[str, Any] = {"jsonrpc": "2.0", "id": request["id"]}
            match request["method"]:
                case "login":
                    reply["result"] = {
                        "userCode": "ABCD-EFGH",
                        "verificationUri": "https://controller.example/device",
                    }
                case "status":
                    state = (
                        "authenticated"
                        if "id" in self.operator
                        else self.operator.get("state", "pending")
                    )
                    reply["result"] = {"state": state}
                case "token":
                    assert "id" in self.operator
                    if self.cli_offline:
                        reply["error"] = {"code": -32002, "message": "unavailable"}
                    else:
                        reply["result"] = {"accessToken": "personal", "expiresIn": 60}
                case "logout":
                    if "id" in self.operator:
                        self.signed_out += 1
                    reply["result"] = {
                        "revoked": "id" in self.operator and self.revoked
                    }
                case _:
                    raise AssertionError(request["method"])
            child.stdout.readline.return_value = json.dumps(reply).encode() + b"\n"
            return len(line)

        child.stdin.write.side_effect = respond
        return child

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path
        if path == self.unreachable:
            raise httpx.ConnectError("offline", request=request)
        assert request.headers["authorization"] == "Bearer personal"
        match request.method, path:
            case "GET", "/api/me" | "/api/devices/rig-1":
                return httpx.Response(200, json=self.operator)
            case "GET", "/api/subjects":
                assert request.url.params["device"] == "rig-1"
                return self.subjects
            case "GET", "/api/devices/rig-1/config":
                return httpx.Response(200, json=self.config)
            case "PUT", "/api/devices/rig-1/operator/config":
                if self.save_refusal is not None:
                    return self.save_refusal
                return self._save(json.loads(request.content))
            case _:
                raise AssertionError(path)

    def _save(self, body: dict[str, Any]) -> httpx.Response:
        if body["revision"] != self.config["revision"]:
            return problem(409, "revision_stale")
        self.saved.append(body)
        config = copy.deepcopy(self.config)
        assert set(body) == {"revision", "configuration"}
        config["configuration"] = {**body["configuration"], "experimenter": "Ada"}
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
        hardware_path().parent.mkdir(parents=True)
        hardware_path().write_text(json.dumps(HARDWARE))
        self.fake = FakeCogmote()
        self.enterContext(
            patch("cogmote.subprocess.Popen", side_effect=self.fake.spawn)
        )
        self.operator_api = self.enterContext(
            RigClient(
                "https://controller.example",
                "public",
                "rig-1",
                transport=httpx.MockTransport(self.fake.handle),
            )
        )
        self.scene_manager = Mock(stage_level_tables=TABLES)

    def rig(self) -> CogmoteRig:
        if "id" in self.fake.operator and not self.operator_api.operator:
            self.operator_api.sign_in()
            self.operator_api.poll()
        return CogmoteRig(self.operator_api)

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
        self.assertFalse(self.fake.children)
        panel.continue_button.click()
        self.assertFalse(get_run_config_path().exists())
        self.assertEqual(self.fake.saved, [])

    def test_wizard_closes_personal_session_on_cancel(self) -> None:
        self.fake.approve()
        self.rig()
        settings = {
            "COGMOTE_URL": "https://controller.example",
            "COGMOTE_DEVICE_CODE": "rig-1",
            "COGMOTE_CLIENT_ID": "public",
        }
        with (
            patch.dict(os.environ, settings),
            patch(
                "mxbiflow.cogsoma.rig.RigClient", return_value=self.operator_api
            ) as factory,
            patch("mxbiflow.cogsoma.rig.run_wizard", return_value=False),
        ):
            self.assertIsNone(run_rig_wizard(self.scene_manager))
            factory.assert_called_once_with(
                "https://controller.example", "public", "rig-1"
            )
        self.assertIsNone(self.operator_api.operator)
        self.assertEqual(self.fake.signed_out, 1)

    def test_local_continue_preserves_previous_file_before_acceptance(self) -> None:
        path = get_run_config_path()
        path.parent.mkdir(parents=True)
        path.write_text('{"note":"accepted"}')
        rig = self.rig()
        panel = self.experiment_panel(rig)
        panel.line_notes.setText("pending")
        panel.button_continue.click()
        self.assertEqual(path.read_text(), '{"note":"accepted"}')
        saved = rig.saved
        assert isinstance(saved, SavedLocally) and saved.pending
        self.assertEqual(saved.pending.note, "pending")

    def test_missing_settings_disable_sign_in_only(self) -> None:
        panel = MXBIPanel(CogmoteRig(note="Sign-in unavailable."))
        self.assertFalse(panel.button_sign_in.isEnabled())
        self.assertTrue(panel.continue_button.isEnabled())
        self.assertIn("unavailable", panel.label_operator.text())

    def test_offline_login_clears_the_code_and_offers_retry(self) -> None:
        dialog = SignInDialog(self.operator_api)
        self.fake.approve()
        self.fake.unreachable = "/api/me"
        dialog.refresh()
        self.assertIn("Cannot reach", dialog.label_error.text())
        self.assertFalse(dialog.label_code.text())
        self.assertTrue(dialog.label_qr.isHidden())
        self.assertIsNone(self.operator_api.operator)
        self.fake.unreachable = ""
        dialog.button_retry.click()
        self.fake.approve()
        dialog.refresh()
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_pending_denial_clears_code_and_requires_new_process(self) -> None:
        dialog = SignInDialog(self.operator_api)
        self.fake.operator = {"state": "failed"}
        dialog.refresh()
        self.assertIn("Authorization failed", dialog.label_error.text())
        self.assertFalse(dialog.label_code.text())
        self.assertTrue(dialog.label_qr.isHidden())
        self.assertIsNone(self.operator_api.operator)
        self.fake.children[0].wait.assert_called_once()
        dialog.button_retry.click()
        self.fake.approve()
        dialog.refresh()
        self.assertEqual(len(self.fake.children), 2)
        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)

    def test_a_held_sign_in_opens_connected(self) -> None:
        self.fake.approve()
        rig = self.rig()
        panel = MXBIPanel(rig)

        self.assertTrue(rig.signed_in)
        self.assertIn("Signed in: Ada", panel.label_operator.text())
        self.assertFalse(panel.button_sign_out.isHidden())
        self.assertEqual(panel.rewarders_group.results()[0].type, "mock")

    def test_revocation_failure_still_discards_the_personal_source(self) -> None:
        self.fake.approve()
        rig = self.rig()
        panel = MXBIPanel(rig)
        self.fake.revoked = False
        panel.button_sign_out.click()
        self.assertFalse(rig.signed_in)
        self.assertIsNone(self.operator_api.operator)
        self.assertIn("Revocation failed", panel.label_error.text())

    def test_the_dialog_shows_the_code_and_accepts_once_approved(self) -> None:
        dialog = SignInDialog(self.operator_api)

        dialog.refresh()
        self.assertIsNone(dialog.operator)
        self.assertIn("ABCD-EFGH", dialog.label_code.text())
        self.assertFalse(dialog.label_qr.pixmap().isNull())
        self.fake.approve()
        dialog.refresh()

        self.assertEqual(dialog.result(), QDialog.DialogCode.Accepted)
        assert dialog.operator is not None
        self.assertEqual(dialog.operator.name, "Ada")

    def test_cancelling_the_dialog_cancels_the_pending_sign_in(self) -> None:
        dialog = SignInDialog(self.operator_api)
        dialog.button_cancel.click()

        self.assertEqual(self.fake.signed_out, 0)
        self.fake.children[-1].stdin.close.assert_called_once()
        self.fake.children[-1].wait.assert_called_once()
        self.assertIsNone(self.operator_api.operator)

    def test_an_ended_sign_in_in_the_dialog_offers_another(self) -> None:
        dialog = SignInDialog(self.operator_api)
        self.fake.operator = {"state": "expired"}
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

    def test_hardware_stays_local(self) -> None:
        panel = MXBIPanel(self.rig())
        panel.continue_button.click()
        self.assertEqual(panel.result(), QDialog.DialogCode.Accepted)
        self.assertFalse(self.fake.saved)
        self.assertEqual(
            json.loads(hardware_path().read_text())["rewarders"][0]["type"], "mock"
        )

    def test_nonrecording_local_subject_needs_no_directory_id(self) -> None:
        self.fake.config["configuration"]["subjects"][0]["id"] = None
        panel = self.experiment_panel(self.rig())
        panel.button_continue.click()
        [body] = self.fake.saved
        self.assertIsNone(body["configuration"]["subjects"][0]["id"])

    def test_independent_switches_saved_without_context_or_hardware(self) -> None:
        recording = {"protocol_id": str(UUID(int=5)), "repository_id": str(UUID(int=6))}
        self.fake.config["configuration"]["cogmatrix"] = recording
        panel = self.experiment_panel(self.rig())
        group = panel.group_config
        self.assertFalse(
            any(
                box.isChecked()
                for box in (group.audio, group.video, group.report, group.matrix)
            )
        )
        group.audio.setChecked(True)
        group.video.setChecked(True)
        group.matrix.setChecked(True)
        panel.button_continue.click()
        [body] = self.fake.saved
        self.assertEqual(set(body), {"revision", "configuration"})
        config = body["configuration"]
        self.assertTrue(config["enable_audio"])
        self.assertTrue(config["record_video"])
        self.assertFalse(config["send_report"])
        self.assertTrue(config["cogmatrix"]["enabled"])
        for key, value in recording.items():
            self.assertEqual(config["cogmatrix"][key], value)
        self.assertNotIn("context", config)
        self.assertNotIn("hardware", config)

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
            body["configuration"],
            SessionConfig.model_validate(
                {
                    **operator_config_answer()["configuration"],
                    "experimenter": "Ada",
                    "default_scene": "idle",
                    "fault_fallback": None,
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

        self.assertEqual(len(self.fake.saved), 1)
        saved = SessionConfig.model_validate(self.fake.config["configuration"])
        self.assertEqual(rig.saved, SavedToCogmote(saved))

    def test_signed_out_the_run_starts_from_the_files(self) -> None:
        self.fake.operator = {"state": "signed_out"}

        self.assertEqual(self.rig().saved, SavedLocally())

    def test_an_animal_found_in_cogmatrix_can_take_part(self) -> None:
        self.fake.subjects = httpx.Response(
            200, json=[s.model_dump(mode="json") for s in (OLI, PAX)]
        )
        panel = self.experiment_panel(self.rig())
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
            [s["id"] for s in body["configuration"]["subjects"]],
            [
                "00000000-0000-4000-8000-000000000001",
                "00000000-0000-4000-8000-000000000002",
                str(OLI.id),
            ],
        )

    def test_a_refused_list_leaves_the_configured_animals_and_says_why(self) -> None:
        self.fake.subjects = problem(502)
        panel = self.experiment_panel(self.rig())

        self.assertEqual(offered(panel), ["Mira", "Nico"])
        self.assertIn("cannot list other animals", panel.label_notice.text())

    def test_the_configured_animals_are_offered_and_kept_offline(self) -> None:
        panel = self.experiment_panel(self.rig())

        self.assertEqual(offered(panel), ["Mira", "Nico"])
        self.assertIn("Connect CogMatrix in cogmote", panel.label_notice.text())
        self.assertEqual(
            json.loads(get_database_path().read_text())["animals"],
            {"t1": "Mira", "t2": "Nico"},
        )

    def test_temporary_token_outage_requires_explicit_save_retry(self) -> None:
        rig = self.rig()
        panel = self.experiment_panel(rig)
        self.fake.cli_offline = True
        panel.button_continue.click()
        self.assertTrue(rig.signed_in)
        self.assertIn("Save unconfirmed", panel.label_error.text())
        self.assertFalse(self.fake.saved)
        self.fake.cli_offline = False
        panel.button_continue.click()
        self.assertEqual(len(self.fake.saved), 1)
        self.assertEqual(len(self.fake.children), 1)

    def test_dead_cli_blocks_save_without_local_fallback(self) -> None:
        rig = self.rig()
        panel = self.experiment_panel(rig)
        child = self.fake.children[-1]
        child.stdout.readline.side_effect = [b""]
        panel.button_continue.click()
        child.wait.assert_called_once()
        self.assertFalse(rig.signed_in)
        self.assertFalse(panel.button_continue.isEnabled())
        self.assertIn("Sign in again", panel.label_error.text())
        self.assertNotIn("Ada", panel.label_operator.text())
        self.assertEqual(len(self.fake.children), 1)
        self.assertFalse(self.fake.saved)
        self.assertFalse(get_run_config_path().exists())

    def test_expired_operator_cannot_continue_with_cached_configuration(self) -> None:
        rig = self.rig()
        panel = self.experiment_panel(rig)
        self.fake.save_refusal = problem(401)
        panel.button_continue.click()
        self.assertFalse(rig.signed_in)
        self.assertFalse(panel.button_continue.isEnabled())
        self.assertNotIn("Ada", panel.label_operator.text())
        self.assertIn("Sign in again", panel.label_error.text())
        self.assertFalse(self.fake.saved)

    def test_denied_save_never_changes_identity_or_starts_a_run(self) -> None:
        rig = self.rig()
        panel = self.experiment_panel(rig)
        self.fake.save_refusal = problem(403)
        panel.button_continue.click()
        self.assertNotEqual(panel.result(), QDialog.DialogCode.Accepted)
        self.assertIn("403", panel.label_error.text())
        self.assertTrue(rig.signed_in)
        self.assertFalse(self.fake.saved)
        self.assertFalse(get_run_config_path().exists())

    def test_unreachable_save_never_falls_back_to_local_files(self) -> None:
        rig = self.rig()
        panel = self.experiment_panel(rig)
        self.fake.unreachable = "/api/devices/rig-1/operator/config"
        panel.button_continue.click()
        self.assertIn("Save unconfirmed", panel.label_error.text())
        self.assertTrue(rig.signed_in)
        self.assertNotEqual(panel.result(), QDialog.DialogCode.Accepted)
        self.assertFalse(get_run_config_path().exists())
        self.assertFalse(self.fake.saved)
        self.fake.unreachable = ""
        panel.button_continue.click()
        self.assertEqual(len(self.fake.saved), 1)
        self.assertEqual(panel.result(), QDialog.DialogCode.Accepted)

    def test_a_stale_revision_reloads_and_says_so(self) -> None:
        panel = self.experiment_panel(self.rig())
        self.fake.config = {**self.fake.config, "revision": "r9"}
        self.fake.config["configuration"]["note"] = "edited on the web"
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

    def test_unavailable_configuration_does_not_block_local_hardware(self) -> None:
        self.fake.config["configuration"] = None
        rig = self.rig()
        panel = MXBIPanel(rig)
        self.assertTrue(panel.continue_button.isEnabled())
        self.assertFalse(self.experiment_panel(rig).button_continue.isEnabled())

    def test_a_stage_the_experiment_lacks_blocks_the_experiment_panel(self) -> None:
        session = self.fake.config["configuration"]
        session["subjects"][0]["config"]["stage"] = "gone"
        panel = self.experiment_panel(self.rig())

        self.assertIn("unknown stages gone", panel.label_error.text())
        self.assertFalse(panel.button_continue.isEnabled())


if __name__ == "__main__":
    unittest.main()
