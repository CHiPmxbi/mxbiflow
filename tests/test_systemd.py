import os
import socket
import tempfile
import unittest
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from mxbiflow.cogsoma.failures import ManagedStartup, report_failures
from mxbiflow.errors import RunRefused


class NotifyTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        path = str(Path(directory.name) / "notify")
        self.systemd = socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM)
        self.addCleanup(self.systemd.close)
        self.systemd.bind(path)
        environment = patch.dict(os.environ, {"NOTIFY_SOCKET": path})
        environment.start()
        self.addCleanup(environment.stop)
        self.received: list[bytes] = []

    def receive(self) -> None:
        """Read one message and its barrier, as systemd does."""
        self.received.append(self.systemd.recv(65536))
        barrier, fds, _flags, _address = socket.recv_fds(self.systemd, 64, 1)
        self.received.append(barrier)
        for fd in fds:
            os.close(fd)

    def test_ready_then_crash_does_not_reject(self) -> None:
        reader = Thread(target=self.receive, daemon=True)
        reader.start()
        with self.assertRaisesRegex(RuntimeError, "crash"), ManagedStartup() as startup:
            startup.ready()
            with self.assertRaises(RuntimeError):
                startup.ready()
            raise RuntimeError("crash")
        reader.join(2)
        self.assertEqual(self.received, [b"READY=1", b"BARRIER=1"])
        self.systemd.setblocking(False)
        with self.assertRaises(BlockingIOError):
            self.systemd.recv(32)

    @patch("mxbiflow.cogsoma.failures.notify")
    def test_reject_before_exit(self, notify: object) -> None:
        reader = Thread(target=self.receive, daemon=True)
        reader.start()

        @report_failures
        def launch() -> None:
            with ManagedStartup():
                raise RunRefused("invalid\n  input")

        with self.assertRaises(SystemExit) as error:
            launch()
        self.assertEqual(error.exception.code, 1)
        reader.join(2)
        self.assertEqual(self.received, [b"STATUS=invalid input", b"BARRIER=1"])

    def test_long_unicode_reason_is_formatted_by_sdk(self) -> None:
        from pymotego import Startup

        # macOS datagram limits are lower than the target's 4096 byte limit.
        with (
            patch("socket.socket") as sock,
            patch("socket.send_fds"),
            patch("select.select", return_value=([1], [], [])),
        ):
            Startup().reject("实验\n" * 2000)
        payload = sock.return_value.__enter__.return_value.send.call_args.args[0]
        self.assertLess(len(payload), 4096)
        text = payload.decode()
        self.assertTrue(text.startswith("STATUS=实验 实验"))
        self.assertNotIn("\n", text)

    def test_send_error_preserves_original_failure(self) -> None:
        del os.environ["NOTIFY_SOCKET"]
        with (
            self.assertLogs("mxbiflow", "ERROR"),
            self.assertRaisesRegex(ValueError, "original"),
            ManagedStartup(),
        ):
            raise ValueError("original")
        with self.assertRaises(OSError), ManagedStartup() as startup:
            startup.ready()
