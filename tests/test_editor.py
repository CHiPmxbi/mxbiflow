"""``mxbiflow editor``: cogforge's simulator runs its trials in the runner."""

import json
import unittest
from pathlib import Path
from typing import Any

from cogforge import create_app, origins_of
from starlette.testclient import TestClient, WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from mxbiflow.editor import editor_socket
from mxbiflow.editor.protocol import PROTOCOL

EXPERIMENT: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures" / "two_pictures.experiment.json").read_text(
        encoding="utf-8"
    )
)
STAGE = EXPERIMENT["stages"][0]
VALUES = {param["name"]: param["default"] for param in STAGE["machine"]["parameters"]}
UI = "http://localhost:5180"
# cogforge's example of a stage with its flow.
FLOWED: dict[str, Any] = json.loads(
    (Path(__file__).parent / "fixtures" / "flows" / "two_pictures.json").read_text(
        encoding="utf-8"
    )
)


def start() -> dict[str, Any]:
    return {"kind": "start", "stage": STAGE, "values": VALUES, "inputs": {}}


class EditorTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(
            create_app(ui=None, origins=origins_of(UI), sockets={"/ws": editor_socket})
        )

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

    def test_a_flow_prepares_a_trial_and_decides_after_it(self) -> None:
        run = {
            "stage": FLOWED["stage"],
            "flow": FLOWED["flow"],
            "level": 1,
            "memory": {},
            "config": None,
        }
        with self.connect() as ws:
            ws.receive_json()
            ws.send_json({"kind": "prepare", **run})
            prepared = ws.receive_json()
            self.assertEqual(prepared["kind"], "prepared")
            self.assertIn(prepared["values"]["on_left"], ("reward", "error"))
            self.assertEqual(prepared["values"]["reward_ms"], 50)

            visited = [{"state": "choice", "t": 0}, {"state": "reward", "t": 10}]
            ws.send_json(
                {
                    "kind": "decide",
                    **run,
                    "prepared": prepared["trace"],
                    "visited": visited,
                }
            )
            decided = ws.receive_json()
        self.assertEqual(decided["kind"], "decided")
        self.assertEqual(decided["action"], "none")
        self.assertEqual(
            decided["memory"],
            {"settle": {"level": 1, "trials": 1, "counted": 1, "hits": 1}},
        )
        # What was drawn before the trial is the same after it.
        self.assertEqual(decided["trace"]["side"], prepared["trace"]["side"])

    def test_a_flow_that_cannot_run_says_why(self) -> None:
        run = {
            "stage": FLOWED["stage"],
            "flow": FLOWED["flow"],
            "memory": {},
            "config": None,
        }
        with self.connect() as ws:
            ws.receive_json()
            ws.send_json({"kind": "prepare", "level": 4, **run})
            self.assertEqual(
                ws.receive_json(),
                {
                    "kind": "failed",
                    "message": "levels: no row for level 4",
                },
            )
            ws.send_json(
                {
                    "kind": "decide",
                    "level": 1,
                    **run,
                    "prepared": {},
                    "visited": [{"state": "choice", "t": 0}],
                }
            )
            self.assertIn("without an outcome", ws.receive_json()["message"])

    def test_the_functions_of_the_project_it_runs_in(self) -> None:
        # The tests run in mxbiflow's repository, whose pyproject.toml names its examples.
        two_ac: dict[str, Any] = json.loads(
            (Path(__file__).parent / "fixtures" / "flows" / "2ac.json").read_text(
                encoding="utf-8"
            )
        )
        name = "visual_two_choice_training"
        with self.connect() as ws:
            ws.receive_json()
            # A flow that calls one loads them when first asked to run.
            ws.send_json(
                {
                    "kind": "prepare",
                    "stage": next(s for s in two_ac["stages"] if s["name"] == name),
                    "flow": two_ac["flows"][name],
                    "level": 1,
                    "memory": {},
                    "config": two_ac["configs"][name],
                }
            )
            prepared = ws.receive_json()
            self.assertEqual(prepared["kind"], "prepared")
            self.assertIn("tone_ms", prepared["trace"])
            ws.send_json({"kind": "functions"})
            reply = ws.receive_json()
        self.assertEqual(reply["kind"], "functions")
        self.assertEqual(reply["modules"], ["mxbiflow.flow.examples"])
        self.assertEqual(reply["problems"], [])
        [function] = reply["functions"]
        self.assertEqual(function["name"], "whole_tone_units")
        self.assertEqual(
            [(port["name"], port["type"]) for port in function["inputs"]],
            [("drawn_ms", "number"), ("unit_ms", "number"), ("interval_ms", "number")],
        )
        self.assertEqual(
            function["outputs"],
            [{"name": "value", "type": "number", "optional": False}],
        )
