"""cagelab-2 boards from the host: finding them on USB, a connection that carries the
board protocol's lines (``link``), and loading firmware with the loaders' tools
(``firmware``). cogforge's board manager reaches boards through these, behind
``mxbiflow editor``."""

from .firmware import FirmwareError, Loader, load
from .link import Found, Link, LinkError, open_serial, open_tcp, scan

__all__ = [
    "FirmwareError",
    "Found",
    "Link",
    "LinkError",
    "Loader",
    "load",
    "open_serial",
    "open_tcp",
    "scan",
]
