"""A connection to a cagelab-2 board over USB serial or TCP, carrying the board protocol's
lines (cagelab-2 ``docs/protocol.md``). It knows nothing of the messages themselves."""

import asyncio
import socket
import threading
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass

import serial
from serial.tools import list_ports
from serial.tools.list_ports_common import ListPortInfo

#: The USB strings a cagelab-2 board carries.
MANUFACTURER = "cagelab"
PRODUCT = "cagelab-2 "
#: A line longer than this ends the connection: what sends it is not a board.
MAX_LINE = 1024 * 1024
CONNECT_S = 3.0
#: How long a serial read waits, so a closed link lets its reader go.
POLL_S = 0.1


class LinkError(Exception):
    """The board cannot be reached, or the connection to it failed; the message says why."""


@dataclass(frozen=True)
class Found:
    """A board seen on USB, from its USB strings alone: its port is not opened."""

    port: str
    board: str
    serial: str | None


def found(port: ListPortInfo) -> Found | None:
    """The board on this port, if its USB strings name a cagelab-2 board."""
    # macOS lists each port twice; the `tty.` one waits for a carrier that never comes.
    if port.vid is None or port.device.startswith("/dev/tty."):
        return None
    if port.manufacturer != MANUFACTURER or not (port.product or "").startswith(
        PRODUCT
    ):
        return None
    board = (port.product or "").removeprefix(PRODUCT)
    return (
        Found(port=port.device, board=board, serial=port.serial_number)
        if board
        else None
    )


def scan() -> list[Found]:
    """The cagelab-2 boards on USB."""
    try:
        ports = list_ports.comports()
    except OSError as error:
        raise LinkError(f"cannot list serial ports: {error}") from error
    return [board for port in ports if (board := found(port)) is not None]


class Link:
    """An open connection: lines from the board come from :meth:`lines`, lines to it go
    with :meth:`send`, and :meth:`close` lets it go."""

    def __init__(
        self,
        *,
        reader: asyncio.StreamReader,
        write: Callable[[bytes], Awaitable[None]],
        close: Callable[[], None],
    ) -> None:
        self._reader = reader
        self._write = write
        self._close = close

    async def lines(self) -> AsyncIterator[str]:
        """Every line from the board, without its line ending, until the connection ends;
        then :class:`LinkError` says why."""
        while True:
            try:
                raw = await self._reader.readuntil(b"\n")
            except asyncio.IncompleteReadError as error:
                raise LinkError("the board closed the connection") from error
            except asyncio.LimitOverrunError as error:
                raise LinkError(
                    f"the board sent a line longer than {MAX_LINE} bytes"
                ) from error
            except OSError as error:
                raise LinkError(
                    f"the connection to the board failed: {error}"
                ) from error
            yield raw.rstrip(b"\r\n").decode("utf-8", errors="replace")

    async def send(self, line: str) -> None:
        """Sends one line; the line feed is added here."""
        try:
            await self._write(f"{line}\n".encode())
        except (OSError, serial.SerialException) as error:
            raise LinkError(f"cannot send to the board: {error}") from error

    def close(self) -> None:
        self._close()


async def open_tcp(address: str) -> Link:
    """Connects to a board at ``host:port``."""
    host, _, port = address.rpartition(":")
    if not host or not port.isdigit():
        raise LinkError(f'"{address}" is not host:port')
    try:
        reader, writer = await asyncio.wait_for(
            asyncio.open_connection(host, int(port), limit=MAX_LINE), CONNECT_S
        )
    except (OSError, TimeoutError) as error:
        reason = error if str(error) else "no answer"
        raise LinkError(f"cannot connect to {address}: {reason}") from error
    sock = writer.get_extra_info("socket")
    if sock is not None:
        sock.setsockopt(socket.IPPROTO_TCP, socket.TCP_NODELAY, 1)

    async def write(data: bytes) -> None:
        writer.write(data)
        await writer.drain()

    return Link(reader=reader, write=write, close=writer.close)


async def open_serial(port: str) -> Link:
    """Opens a board's USB serial port and reads it on a thread of its own."""
    try:
        # The baud rate means nothing on USB CDC. Boards wait for the host to raise DTR
        # before they talk, which opening the port does.
        device = await asyncio.to_thread(
            serial.Serial, port, 115_200, timeout=POLL_S, write_timeout=CONNECT_S
        )
    except (OSError, serial.SerialException) as error:
        raise LinkError(f"cannot open {port}: {error}") from error
    loop = asyncio.get_running_loop()
    reader = asyncio.StreamReader(limit=MAX_LINE, loop=loop)
    stop = threading.Event()

    def read() -> None:
        try:
            while not stop.is_set():
                data = device.read(4096)
                if data:
                    loop.call_soon_threadsafe(reader.feed_data, data)
        except (OSError, serial.SerialException) as error:
            if not stop.is_set():
                loop.call_soon_threadsafe(
                    reader.set_exception,
                    LinkError(f"the connection to the board failed: {error}"),
                )
                return
        finally:
            device.close()
        loop.call_soon_threadsafe(reader.feed_eof)

    threading.Thread(target=read, name=f"board {port}", daemon=True).start()

    async def write(data: bytes) -> None:
        await asyncio.to_thread(device.write, data)

    # The reader lets go of the port within one POLL_S.
    return Link(reader=reader, write=write, close=stop.set)
