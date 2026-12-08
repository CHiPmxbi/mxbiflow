"""Loads firmware onto a board that is in its microcontroller's own loader, with that
loader's tool: picotool for RP2350 boards, teensy_loader_cli for Teensy 4.1 boards. The
tools are not part of mxbiflow; they have to be installed."""

import asyncio
import os
import shutil
import time
from collections.abc import Callable
from enum import StrEnum
from pathlib import Path

#: How long an RP2350 board may take to show up in its loader after ``reboot``.
APPEAR_S = 10.0
RETRY_S = 1.0
#: The longest one run of a tool may take, waiting for the board included.
LOAD_S = 60.0
#: Where tools often are that a PATH left to a program started from a desktop leaves out.
ELSEWHERE = ("/opt/homebrew/bin", "/usr/local/bin") if os.name == "posix" else ()


class Loader(StrEnum):
    RP2350 = "rp2350"
    TEENSY41 = "teensy41"


class FirmwareError(Exception):
    """The firmware could not be loaded; the message says why."""


def find_tool(tool: str) -> Path:
    """The tool on the PATH, or in a place a PATH often leaves out."""
    path = os.pathsep.join([os.environ.get("PATH", ""), *ELSEWHERE])
    found = shutil.which(tool, path=path)
    if found is None:
        raise FirmwareError(f"{tool} was not found: install it and put it on the PATH")
    return Path(found)


async def load(*, loader: Loader, file: Path, on_output: Callable[[str], None]) -> None:
    """Loads the file onto the one board that is in its loader and starts it.
    ``on_output`` gets the tool's output line by line."""
    if not file.is_file():
        raise FirmwareError(f"{file} is not a file")
    if loader is Loader.TEENSY41:
        tool = find_tool("teensy_loader_cli")
        await run(
            tool=tool,
            args=["--mcu=TEENSY41", "-w", "-v", str(file)],
            limit_s=LOAD_S,
            on_output=on_output,
        )
        return
    tool = find_tool("picotool")
    # picotool does not wait for the board, which takes a moment to come up in its loader.
    started = time.monotonic()
    while True:
        try:
            await run(
                tool=tool,
                args=["load", "-v", "-x", str(file)],
                limit_s=LOAD_S,
                on_output=on_output,
            )
            return
        except FirmwareError:
            if time.monotonic() - started >= APPEAR_S:
                raise
        on_output(
            "picotool failed, perhaps the board is not in its loader yet; trying again"
        )
        await asyncio.sleep(RETRY_S)


async def run(
    *, tool: Path, args: list[str], limit_s: float, on_output: Callable[[str], None]
) -> None:
    """Runs the tool. An exit code other than 0, or no end within ``limit_s``, is an error
    that carries the tool's last line."""
    name = tool.stem
    try:
        process = await asyncio.create_subprocess_exec(
            tool,
            *args,
            stdin=asyncio.subprocess.DEVNULL,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
        )
    except OSError as error:
        raise FirmwareError(f"cannot start {name}: {error}") from error
    last: list[str] = []

    def output(line: str) -> None:
        last[:] = [line]
        on_output(line)

    assert process.stdout is not None and process.stderr is not None
    reading = [
        asyncio.create_task(_read_lines(process.stdout, output)),
        asyncio.create_task(_read_lines(process.stderr, output)),
    ]
    _, pending = await asyncio.wait(reading, timeout=limit_s)
    if pending:
        process.kill()
        for task in pending:
            task.cancel()
        await asyncio.wait(pending)
        await process.wait()
        raise FirmwareError(
            f"{name} did not finish within {limit_s:g} s; "
            "no board in its loader was found on USB"
        )
    for task in reading:
        task.result()
    code = await process.wait()
    if code == 0:
        return
    said = f"exit code {code}" if code > 0 else "a signal"
    raise FirmwareError(
        f"{name} failed ({said}): {last[0]}" if last else f"{name} failed ({said})"
    )


async def _read_lines(
    pipe: asyncio.StreamReader, output: Callable[[str], None]
) -> None:
    """Gives what the pipe carries as lines. Progress bars redraw with a carriage return,
    so that ends a line too."""
    pending = b""
    while chunk := await pipe.read(1024):
        pending += chunk
        *lines, pending = pending.replace(b"\r", b"\n").split(b"\n")
        for line in lines:
            text = line.decode("utf-8", errors="replace").strip()
            if text:
                output(text)
    rest = pending.decode("utf-8", errors="replace").strip()
    if rest:
        output(rest)
