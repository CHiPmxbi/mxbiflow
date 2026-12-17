"""Report the start of a run to systemd (``Type=notify``, #343).

cogmoteGO's ``systemctl start`` waits until the run is ready or has exited, and
reads the reason of a refused run from the unit's status text. Outside a unit of
that type there is no ``NOTIFY_SOCKET`` and nothing is sent.
"""

import os
import select
import socket

from ..utils.logger import logger

BARRIER_TIMEOUT_S = 5.0
#: systemd ignores a message over 4096 bytes altogether.
STATUS_LIMIT = 3500


def notify_ready() -> None:
    """The run accepted its configuration and is about to play."""
    _notify(b"READY=1")


def notify_failed(reason: str) -> None:
    """The run does not start; ``reason`` becomes the unit's status text, on one line.

    A long one is cut and says so; the log has all of it.
    """
    status = " ".join(reason.split()).encode()
    if len(status) > STATUS_LIMIT:
        cut = status[:STATUS_LIMIT].decode(errors="ignore")
        status = f"{cut} ... (cut; the log has the rest)".encode()
    _notify(b"STATUS=" + status)


def _notify(message: bytes) -> None:
    """Send ``message`` and wait until systemd has read it, also when the process exits next."""
    address = os.environ.get("NOTIFY_SOCKET")
    if not address:
        return
    if address.startswith("@"):  # an abstract socket
        address = "\0" + address[1:]
    read_end, write_end = os.pipe()
    try:
        with socket.socket(socket.AF_UNIX, socket.SOCK_DGRAM) as notify_socket:
            notify_socket.connect(address)
            notify_socket.send(message)
            # systemd closes the pipe once it has read what came before it.
            socket.send_fds(notify_socket, [b"BARRIER=1"], [write_end])
        os.close(write_end)
        write_end = -1
        if not select.select([read_end], [], [], BARRIER_TIMEOUT_S)[0]:
            logger.warning("systemd did not confirm %r", message)
    except OSError:
        logger.exception("cannot report %r to systemd", message)
    finally:
        os.close(read_end)
        if write_end >= 0:
            os.close(write_end)
