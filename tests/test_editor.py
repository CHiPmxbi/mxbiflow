"""``mxbiflow editor``: cogforge's simulator runs its trials in the runner."""

import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from starlette.testclient import TestClient, WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from mxbiflow.editor.protocol import PROTOCOL
from mxbiflow.editor.server import EditorError, create_app, origins_of

EXPERIMENT: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures" / "two_pictures.experiment.json").read_text(
        encoding="utf-8"
    )
)
STAGE = EXPERIMENT["stages"][0]
VALUES = {param["name"]: param["default"] for param in STAGE["machine"]["parameters"]}
UI = "http://localhost:5180"


def start() -> dict[str, Any]:
    return {"kind": "start", "stage": STAGE, "values": VALUES, "inputs": {}}


class EditorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(create_app(ui=None, origins=origins_of(UI)))

    def connect(self, origin: str = UI) -> WebSocketTestSession:
        return self.client.websocket_connect("/ws", headers={"origin": origin})

    def test_says_hello(self) -> None:
        with self.connect() as ws:
            hello = ws.receive_json()
        self.assertEqual(hello["kind"], "hello")
        self.assertEqual(hello["protocol"], PROTOCOL)

    def test_refuses_another_page(self) -> None:
        with (
            self.assertRaises(WebSocketDisconnect) as refused,
            self.connect("https://example.com") as ws,
        ):
            ws.receive_json()
        self.assertEqual(refused.exception.code, 1008)

    def test_the_same_machine_under_both_names(self) -> None:
        with self.connect("http://127.0.0.1:5180") as ws:
            self.assertEqual(ws.receive_json()["kind"], "hello")

    def test_runs_a_trial(self) -> None:
        with self.connect() as ws:
            ws.receive_json()
            ws.send_json(start())
            trial = ws.receive_json()
            self.assertEqual(trial["state"], "wait")
            self.assertEqual(
                [mark["text"] for mark in trial["host"]],
                ["show grey", "show fixation", "play cue"],
            )
            self.assertEqual(
                [level["input"] for level in trial["levels"]],
                ["lick_left", "lick_right", "screen_on"],
            )

            # The cue ends, the pictures show and the photodiode sees them.
            ws.send_json({"kind": "advance", "t": 3000})
            trial = ws.receive_json()
            self.assertEqual(trial["state"], "choice")
            self.assertEqual(trial["shown"], ["grey", "A", "B"])
            self.assertIn(
                {"t": trial["levels"][3]["t"], "input": "screen_on", "high": True},
                trial["levels"],
            )

            ws.send_json(
                {"kind": "input", "input": "lick_left", "high": True, "t": 3500}
            )
            trial = ws.receive_json()
            self.assertEqual(trial["state"], "reward")
            self.assertTrue(trial["outputs"]["reward"])

            ws.send_json({"kind": "advance", "t": 4000})
            trial = ws.receive_json()
        self.assertIsNone(trial["state"])
        self.assertEqual(trial["outcome"], "correct")
        self.assertEqual(
            [visit["state"] for visit in trial["visited"]],
            ["wait", "show", "choice", "reward"],
        )

    def test_a_touch_is_a_host_event(self) -> None:
        with self.connect() as ws:
            ws.receive_json()
            ws.send_json(start())
            ws.receive_json()
            ws.send_json({"kind": "touch", "x": 1, "y": 1, "t": 10})
            trial = ws.receive_json()
        self.assertIn({"t": 10, "kind": "event", "text": "screen.touch"}, trial["host"])

    def test_stopped(self) -> None:
        with self.connect() as ws:
            ws.receive_json()
            ws.send_json(start())
            ws.receive_json()
            ws.send_json({"kind": "stop", "t": 100})
            trial = ws.receive_json()
        self.assertIsNone(trial["state"])
        self.assertEqual(trial["shown"], [])
        self.assertTrue(trial["flashing"])

    def test_refuses_what_cannot_be_done(self) -> None:
        with self.connect() as ws:
            ws.receive_json()
            ws.send_json({"kind": "advance", "t": 10})
            self.assertEqual(
                ws.receive_json(), {"kind": "failed", "message": "no trial has started"}
            )
            ws.send_json(start())
            ws.receive_json()
            ws.send_json({"kind": "advance", "t": 100})
            ws.receive_json()
            ws.send_json({"kind": "advance", "t": 50})
            self.assertIn("time went back", ws.receive_json()["message"])
            ws.send_json({"kind": "input", "input": "lever", "high": True, "t": 100})
            self.assertIn('no input "lever"', ws.receive_json()["message"])
            ws.send_json({"kind": "jump"})
            self.assertIn("not a request", ws.receive_json()["message"])


class UITests(unittest.TestCase):
    def test_serves_the_ui(self) -> None:
        with tempfile.TemporaryDirectory() as folder:
            (Path(folder) / "index.html").write_text(
                "<p>cogforge</p>", encoding="utf-8"
            )
            client = TestClient(create_app(ui=Path(folder), origins=frozenset()))
            self.assertIn("cogforge", client.get("/").text)

    def test_origins(self) -> None:
        self.assertEqual(
            origins_of("http://localhost:5180/"),
            {"http://localhost:5180", "http://127.0.0.1:5180"},
        )
        with self.assertRaises(EditorError):
            origins_of("localhost:5180")
