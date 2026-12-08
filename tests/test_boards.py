"""``mxbiflow.boards``: the lines to and from a board, and loading its firmware."""

import asyncio
import os
import stat
import tempfile
import unittest
from pathlib import Path
from unittest import mock

from serial.tools.list_ports_common import ListPortInfo

from mxbiflow.boards import FirmwareError, Found, LinkError, Loader, firmware, link
from mxbiflow.boards.firmware import find_tool, load, run
from mxbiflow.boards.link import found, open_tcp, scan


def port(
    device: str,
    *,
    manufacturer: str | None = "cagelab",
    product: str | None = "cagelab-2 rt-core",
) -> ListPortInfo:
    info = ListPortInfo(device, skip_link_detection=True)
    info.vid = 0x2E8A
    info.manufacturer = manufacturer
    info.product = product
    info.serial_number = "E66"
    return info


class ScanTests(unittest.TestCase):
    def test_a_board(self) -> None:
        self.assertEqual(
            found(port("/dev/cu.usbmodem1")),
            Found(port="/dev/cu.usbmodem1", board="rt-core", serial="E66"),
        )

    def test_not_a_board(self) -> None:
        self.assertIsNone(found(port("/dev/cu.usbmodem1", manufacturer="Raspberry")))
        self.assertIsNone(found(port("/dev/cu.usbmodem1", product="Pico")))
        self.assertIsNone(found(port("/dev/cu.usbmodem1", product="cagelab-2 ")))
        # macOS lists each port twice.
        self.assertIsNone(found(port("/dev/tty.usbmodem1")))
        no_usb = port("/dev/ttyS0")
        no_usb.vid = None
        self.assertIsNone(found(no_usb))

    def test_scan(self) -> None:
        ports = [port("/dev/cu.usbmodem1"), port("/dev/cu.Bluetooth", product=None)]
        with mock.patch.object(link.list_ports, "comports", return_value=ports):
            self.assertEqual([board.board for board in scan()], ["rt-core"])


class LinkTests(unittest.IsolatedAsyncioTestCase):
    async def test_lines_both_ways(self) -> None:
        received: asyncio.Queue[bytes] = asyncio.Queue()

        async def board(
            reader: asyncio.StreamReader, writer: asyncio.StreamWriter
        ) -> None:
            writer.write(b"hello\r\nwor")
            await writer.drain()
            await asyncio.sleep(0.05)
            writer.write(b"ld\n")
            await received.put(await reader.readline())
            writer.close()

        server = await asyncio.start_server(board, "127.0.0.1", 0)
        address = f"127.0.0.1:{server.sockets[0].getsockname()[1]}"
        async with server:
            connection = await open_tcp(address)
            await connection.send("ping")
            lines: list[str] = []
            with self.assertRaises(LinkError) as ended:
                async for line in connection.lines():
                    lines.append(line)
            connection.close()
        self.assertEqual(lines, ["hello", "world"])
        self.assertEqual(str(ended.exception), "the board closed the connection")
        self.assertEqual(await received.get(), b"ping\n")

    async def test_nobody_there(self) -> None:
        server = await asyncio.start_server(lambda r, w: None, "127.0.0.1", 0)
        free = server.sockets[0].getsockname()[1]
        server.close()
        await server.wait_closed()
        with self.assertRaises(LinkError) as refused:
            await open_tcp(f"127.0.0.1:{free}")
        self.assertIn(f"cannot connect to 127.0.0.1:{free}", str(refused.exception))

    async def test_not_an_address(self) -> None:
        with self.assertRaises(LinkError) as wrong:
            await open_tcp("rt-core")
        self.assertEqual(str(wrong.exception), '"rt-core" is not host:port')


class FirmwareTests(unittest.IsolatedAsyncioTestCase):
    def setUp(self) -> None:
        self.folder = tempfile.TemporaryDirectory()
        self.tools = Path(self.folder.name)
        path = f"{self.tools}{os.pathsep}{os.environ.get('PATH', '')}"
        patched = mock.patch.dict(os.environ, {"PATH": path})
        patched.start()
        self.addCleanup(patched.stop)
        self.addCleanup(self.folder.cleanup)
        self.file = self.tools / "firmware.uf2"
        self.file.write_bytes(b"\0")

    def tool(self, name: str, script: str) -> Path:
        tool = self.tools / name
        tool.write_text(f"#!/bin/sh\n{script}\n", encoding="utf-8")
        tool.chmod(tool.stat().st_mode | stat.S_IXUSR)
        return tool

    async def test_progress_comes_line_by_line(self) -> None:
        tool = self.tool("fake", r"printf 'Loading 10%%\rLoading 90%%\r\nDone\n'")
        output: list[str] = []
        await run(tool=tool, args=[], limit_s=5, on_output=output.append)
        self.assertEqual(output, ["Loading 10%", "Loading 90%", "Done"])

    async def test_a_failure_says_the_last_line(self) -> None:
        tool = self.tool("fake", "echo 'no device found' >&2\nexit 3")
        with self.assertRaises(FirmwareError) as failed:
            await run(tool=tool, args=[], limit_s=5, on_output=lambda line: None)
        self.assertEqual(
            str(failed.exception), "fake failed (exit code 3): no device found"
        )

    async def test_a_tool_that_does_not_end(self) -> None:
        tool = self.tool("fake", "exec sleep 5")
        with self.assertRaises(FirmwareError) as failed:
            await run(tool=tool, args=[], limit_s=0.2, on_output=lambda line: None)
        self.assertIn("did not finish within 0.2 s", str(failed.exception))

    async def test_teensy(self) -> None:
        self.tool("teensy_loader_cli", 'echo "$@"')
        output: list[str] = []
        await load(loader=Loader.TEENSY41, file=self.file, on_output=output.append)
        self.assertEqual(output, [f"--mcu=TEENSY41 -w -v {self.file}"])

    async def test_picotool_waits_for_the_board(self) -> None:
        tries = self.tools / "tries"
        self.tool(
            "picotool",
            f'echo x >> "{tries}"\n'
            f'[ "$(wc -l < "{tries}")" -ge 2 ] || {{ echo "no device" >&2; exit 1; }}\n'
            'echo "loaded $4"',
        )
        output: list[str] = []
        with (
            mock.patch.object(firmware, "RETRY_S", 0.01),
            mock.patch.object(firmware, "APPEAR_S", 5.0),
        ):
            await load(loader=Loader.RP2350, file=self.file, on_output=output.append)
        self.assertEqual(output[0], "no device")
        self.assertIn("trying again", output[1])
        self.assertEqual(output[2], f"loaded {self.file}")

    async def test_picotool_gives_up(self) -> None:
        self.tool("picotool", 'echo "no device" >&2\nexit 1')
        with (
            mock.patch.object(firmware, "RETRY_S", 0.01),
            mock.patch.object(firmware, "APPEAR_S", 0.05),
            self.assertRaises(FirmwareError) as failed,
        ):
            await load(loader=Loader.RP2350, file=self.file, on_output=lambda _: None)
        self.assertEqual(
            str(failed.exception), "picotool failed (exit code 1): no device"
        )

    async def test_no_file(self) -> None:
        with self.assertRaises(FirmwareError) as failed:
            await load(
                loader=Loader.TEENSY41,
                file=self.tools / "missing.hex",
                on_output=lambda _: None,
            )
        self.assertIn("is not a file", str(failed.exception))

    def test_no_tool(self) -> None:
        with self.assertRaises(FirmwareError) as failed:
            find_tool("no-such-loader")
        self.assertEqual(
            str(failed.exception),
            "no-such-loader was not found: install it and put it on the PATH",
        )
