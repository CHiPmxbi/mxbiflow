import os
import socket
import tempfile
import unittest
from pathlib import Path
from threading import Thread
from unittest.mock import patch

from mxbiflow.utils import systemd
from mxbiflow.utils.systemd import notify_failed, notify_ready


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

    def test_the_message_is_read_before_the_process_goes_on(self) -> None:
        for notify, message in (
            (notify_ready, b"READY=1"),
            (lambda: notify_failed("two\n  lines"), b"STATUS=two lines"),
        ):
            with self.subTest(message):
                self.received.clear()
                reader = Thread(target=self.receive)
                reader.start()
                notify()
                self.assertEqual(self.received, [message, b"BARRIER=1"])
                reader.join()

    def test_an_unanswered_barrier_only_warns(self) -> None:
        with (
            patch.object(systemd, "BARRIER_TIMEOUT_S", 0.01),
            patch.object(systemd.logger, "warning") as warning,
        ):
            notify_ready()

        warning.assert_called_once()

    def test_without_systemd_nothing_happens(self) -> None:
        with patch.dict(os.environ):
            del os.environ["NOTIFY_SOCKET"]
            notify_ready()


if __name__ == "__main__":
    unittest.main()
