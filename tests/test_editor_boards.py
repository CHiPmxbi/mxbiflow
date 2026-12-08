"""``mxbiflow editor``: cogforge's board manager reaches boards through it."""

import os
import socket
import stat
import tempfile
import threading
import unittest
from pathlib import Path
from typing import Any
from unittest import mock

from serial.tools.list_ports_common import ListPortInfo
from starlette.testclient import TestClient, WebSocketTestSession
from starlette.websockets import WebSocketDisconnect

from mxbiflow.boards import link
from mxbiflow.editor.server import create_app, origins_of

UI = "http://localhost:5180"


class Board:
    """A board on TCP: it greets, answers one line, and hangs up."""

    def __init__(self) -> None:
        self.server = socket.create_server(("127.0.0.1", 0))
        self.address = f"127.0.0.1:{self.server.getsockname()[1]}"
        threading.Thread(target=self.serve, daemon=True).start()

    def serve(self) -> None:
        connection, _ = self.server.accept()
        with connection, connection.makefile("rwb") as lines:
            lines.write(b"board says hi\r\n")
            lines.flush()
            lines.write(b"echo: " + lines.readline())
            lines.flush()
        self.server.close()


class BoardSocketTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(create_app(ui=None, origins=origins_of(UI)))

    def connect(self, path: str, origin: str = UI) -> WebSocketTestSession:
        return self.client.websocket_connect(path, headers={"origin": origin})

    def test_scan(self) -> None:
        board = ListPortInfo("/dev/cu.usbmodem1", skip_link_detection=True)
        board.vid = 0x2E8A
        board.manufacturer = "cagelab"
        board.product = "cagelab-2 rt-core"
        board.serial_number = "E66"
        with (
            mock.patch.object(link.list_ports, "comports", return_value=[board]),
            self.connect("/ws") as ws,
        ):
            ws.receive_json()
            ws.send_json({"kind": "scan"})
            reply = ws.receive_json()
        self.assertEqual(
            reply,
            {
                "kind": "boards",
                "found": [
                    {"port": "/dev/cu.usbmodem1", "board": "rt-core", "serial": "E66"}
                ],
            },
        )

    def test_a_link(self) -> None:
        board = Board()
        with self.connect("/ws/link") as ws:
            ws.send_json(
                {"kind": "open", "target": {"kind": "tcp", "address": board.address}}
            )
            self.assertEqual(ws.receive_json(), {"kind": "opened"})
            self.assertEqual(
                ws.receive_json(), {"kind": "line", "line": "board says hi"}
            )
            ws.send_json({"kind": "send", "line": "ping"})
            self.assertEqual(ws.receive_json(), {"kind": "line", "line": "echo: ping"})
            self.assertEqual(
                ws.receive_json(),
                {"kind": "closed", "reason": "the board closed the connection"},
            )

    def test_a_board_that_is_not_there(self) -> None:
        with self.connect("/ws/link") as ws:
            ws.send_json(
                {"kind": "open", "target": {"kind": "tcp", "address": "rt-core"}}
            )
            self.assertEqual(
                ws.receive_json(),
                {"kind": "closed", "reason": '"rt-core" is not host:port'},
            )

    def test_refuses_another_page(self) -> None:
        for path in ("/ws/link", "/ws/firmware"):
            with (
                self.assertRaises(WebSocketDisconnect) as refused,
                self.connect(path, "https://example.com") as ws,
            ):
                ws.receive_json()
            self.assertEqual(refused.exception.code, 1008)


class FirmwareSocketTests(unittest.TestCase):
    def setUp(self) -> None:
        self.client = TestClient(create_app(ui=None, origins=origins_of(UI)))
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.tools = Path(folder.name)
        path = f"{self.tools}{os.pathsep}{os.environ.get('PATH', '')}"
        patched = mock.patch.dict(os.environ, {"PATH": path})
        patched.start()
        self.addCleanup(patched.stop)

    def teensy(self, script: str) -> None:
        tool = self.tools / "teensy_loader_cli"
        tool.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
        tool.chmod(tool.stat().st_mode | stat.S_IXUSR)

    def load(self, name: str, data: bytes) -> list[dict[str, Any]]:
        with self.client.websocket_connect(
            "/ws/firmware", headers={"origin": UI}
        ) as ws:
            ws.send_json({"kind": "load", "loader": "teensy41", "name": name})
            ws.send_bytes(data)
            messages = [ws.receive_json()]
            while messages[-1]["kind"] == "output":
                messages.append(ws.receive_json())
        return messages

    def test_loads(self) -> None:
        self.teensy('echo "$(basename "$4"): $(cat "$4")"\necho Booting')
        self.assertEqual(
            self.load("../../cagelab-2.hex", b"firmware"),
            [
                {"kind": "output", "line": "cagelab-2.hex: firmware"},
                {"kind": "output", "line": "Booting"},
                {"kind": "loaded"},
            ],
        )

    def test_fails(self) -> None:
        self.teensy("echo 'Waiting for Teensy device...'\nexit 1")
        self.assertEqual(
            self.load("cagelab-2.hex", b"firmware")[-1],
            {
                "kind": "failed",
                "message": "teensy_loader_cli failed (exit code 1): "
                "Waiting for Teensy device...",
            },
        )
