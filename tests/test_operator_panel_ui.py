"""The operator panel against a fake cogmoteGO (#311)."""

import json
import os
import unittest
from typing import Any

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

import httpx
from pymotego import Client
from PySide6.QtWidgets import QApplication, QDialog

from mxbiflow.cogsoma.operator_panel import OperatorPanel

TABLES = {"idle": {"default": [0]}, "train": {"default": [1, 2, 3]}}
GRANT = {
    "user_code": "ABCD-EFGH",
    "verification_uri": "https://id.example/device",
    "verification_uri_complete": "https://id.example/device?code=ABCD-EFGH",
    "expires_at": "2026-12-15T00:00:00Z",
}


def device_config(stage: str = "train", level: int = 1) -> dict[str, Any]:
    return {
        "configuration": {"id": "c1"},
        "experiment": {
            "experiment_name": "task",
            "protocol": {"id": "p1", "name": "P"},
            "repository": {"id": "r1", "name": "R"},
            "subjects": [
                {
                    "id": "s1",
                    "name": "Mira",
                    "rfid_tags": ["t1"],
                    "config": {"stage": stage, "level": level, "stages": {}},
                }
            ],
            "parameters": {"unknown_animal_as": "Mira"},
        },
    }


class FakeCogmoteGO:
    """The operator and subject endpoints of cogmoteGO, in memory."""

    def __init__(self) -> None:
        self.operator: dict[str, Any] = {"state": "signed_out"}
        self.config = device_config()
        self.put_status = 200
        self.saved: list[tuple[str, dict[str, Any]]] = []

    def handle(self, request: httpx.Request) -> httpx.Response:
        path = request.url.path.removeprefix("/api")
        match request.method, path:
            case "GET", "/operator":
                return httpx.Response(200, json=self.operator)
            case "POST", "/operator/sign-in":
                self.operator = {"state": "pending", "pending": GRANT}
                return httpx.Response(200, json=GRANT)
            case "DELETE", "/operator":
                self.operator = {"state": "signed_out"}
                return httpx.Response(204)
            case "GET", "/config":
                return httpx.Response(200, json=self.config)
            case "PUT", _ if path.startswith("/subjects/"):
                if self.put_status != 200:
                    return httpx.Response(
                        self.put_status,
                        json={
                            "type": "about:blank",
                            "title": "Refused",
                            "detail": "no",
                        },
                        headers={"content-type": "application/problem+json"},
                    )
                body = json.loads(request.content)
                self.saved.append((path.removeprefix("/subjects/"), body["config"]))
                subject = self.config["experiment"]["subjects"][0]
                subject["config"] = body["config"]
                return httpx.Response(200, json=subject)
        return httpx.Response(404)

    def approve(self) -> None:
        self.operator = {"state": "signed_in", "name": "Ada", "subject": "u1"}


class OperatorPanelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls) -> None:
        if QApplication.instance() is None:
            QApplication([])

    def setUp(self) -> None:
        self.cogmote = FakeCogmoteGO()
        self.client = Client(transport=httpx.MockTransport(self.cogmote.handle))
        self.addCleanup(self.client.close)

    def panel(self) -> OperatorPanel:
        return OperatorPanel(TABLES, self.client)

    def test_an_operator_already_signed_in_is_shown_and_can_sign_out(self) -> None:
        self.cogmote.approve()
        panel = self.panel()

        self.assertIn("Ada", panel.label_operator.text())
        self.assertTrue(panel.button_sign_out.isEnabled())
        panel.button_sign_out.click()
        self.assertEqual(panel.label_operator.text(), "Not signed in")

    def test_a_sign_in_shows_the_code_until_it_is_approved(self) -> None:
        panel = self.panel()
        panel.button_sign_in.click()

        self.assertIn("ABCD-EFGH", panel.label_code.text())
        self.assertFalse(panel.label_qr.pixmap().isNull())
        self.cogmote.approve()
        panel.refresh_operator()
        self.assertIn("Ada", panel.label_operator.text())
        self.assertEqual(panel.label_code.text(), "")

    def test_continuing_needs_a_sign_in(self) -> None:
        panel = self.panel()
        panel.button_continue.click()

        self.assertIn("sign in", panel.label_error.text())
        self.assertNotEqual(panel.result(), QDialog.DialogCode.Accepted)

    def test_a_changed_level_is_saved_as_the_operator(self) -> None:
        self.cogmote.approve()
        panel = self.panel()
        row = panel._rows[0]  # pyright: ignore[reportPrivateUsage]

        row.level.setCurrentText("3")
        panel.button_continue.click()
        self.assertIn("save or undo", panel.label_error.text())
        row.save.click()

        self.assertEqual(
            self.cogmote.saved, [("s1", {"stage": "train", "level": 3, "stages": {}})]
        )
        self.assertFalse(row.save.isEnabled())
        panel.button_continue.click()
        self.assertEqual(panel.result(), QDialog.DialogCode.Accepted)

    def test_a_refused_sign_in_asks_to_sign_in_again(self) -> None:
        self.cogmote.approve()
        self.cogmote.put_status = 401
        panel = self.panel()
        row = panel._rows[0]  # pyright: ignore[reportPrivateUsage]

        row.level.setCurrentText("2")
        row.save.click()

        self.assertIn("Sign in again", panel.label_error.text())
        self.assertTrue(row.save.isEnabled())

    def test_a_config_without_experiment_is_shown(self) -> None:
        self.cogmote.config = {}
        panel = self.panel()

        self.assertIn("no experiment", panel.label_error.text())


if __name__ == "__main__":
    unittest.main()
