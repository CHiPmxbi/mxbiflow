"""The board manager's WebSockets: one connection to one board (``/ws/link``), and one
firmware load (``/ws/firmware``). The messages are in ``protocol``."""

import asyncio
import logging
import tempfile
from pathlib import Path

from pydantic import BaseModel, ValidationError
from starlette.websockets import WebSocket, WebSocketDisconnect

from ..boards import FirmwareError, Link, LinkError, load, open_serial, open_tcp
from .protocol import (
    Closed,
    Failed,
    LineFrom,
    Loaded,
    LoadFirmware,
    Opened,
    OpenLink,
    Output,
    SendLine,
    SerialTarget,
)

logger = logging.getLogger(__name__)


async def _send(websocket: WebSocket, message: BaseModel) -> None:
    await websocket.send_text(message.model_dump_json(by_alias=True))


async def link_socket(websocket: WebSocket) -> None:
    """Carries the lines of one board both ways until either side ends."""
    try:
        target = OpenLink.model_validate_json(await websocket.receive_text()).target
    except WebSocketDisconnect:
        return
    except ValidationError as error:
        await _send(websocket, Closed(reason=f"not a link the editor knows: {error}"))
        await websocket.close()
        return
    try:
        link = await (
            open_serial(target.port)
            if isinstance(target, SerialTarget)
            else open_tcp(target.address)
        )
    except LinkError as error:
        await _send(websocket, Closed(reason=str(error)))
        await websocket.close()
        return
    await _send(websocket, Opened())
    try:
        reason = await _carry(websocket, link)
    finally:
        link.close()
    if reason is not None:
        await _send(websocket, Closed(reason=reason))
        await websocket.close()


async def _carry(websocket: WebSocket, link: Link) -> str | None:
    """Carries lines until the link ends, and says why; ``None`` once the editor left."""

    async def from_board() -> str:
        try:
            async for line in link.lines():
                await _send(websocket, LineFrom(line=line))
        except LinkError as error:
            return str(error)
        return "the board closed the connection"

    async def to_board() -> str | None:
        try:
            while True:
                text = await websocket.receive_text()
                await link.send(SendLine.model_validate_json(text).line)
        except WebSocketDisconnect:
            return None
        except ValidationError as error:
            return f"not a line the editor knows: {error}"
        except LinkError as error:
            return str(error)

    tasks = [asyncio.create_task(from_board()), asyncio.create_task(to_board())]
    done, pending = await asyncio.wait(tasks, return_when=asyncio.FIRST_COMPLETED)
    for task in pending:
        task.cancel()
    await asyncio.gather(*pending, return_exceptions=True)
    return next(iter(done)).result()


async def firmware_socket(websocket: WebSocket) -> None:
    """Loads one firmware file, sending the tool's output as it comes."""
    try:
        request = LoadFirmware.model_validate_json(await websocket.receive_text())
        data = await websocket.receive_bytes()
    except WebSocketDisconnect:
        return
    except (ValidationError, KeyError) as error:
        await _send(websocket, Failed(message=f"not a load the editor knows: {error}"))
        await websocket.close()
        return
    name = Path(request.name).name
    if not name:
        await _send(websocket, Failed(message="the firmware file has no name"))
        await websocket.close()
        return
    lines: asyncio.Queue[str | None] = asyncio.Queue()

    async def forward() -> None:
        while (line := await lines.get()) is not None:
            await _send(websocket, Output(line=line))

    forwarding = asyncio.create_task(forward())
    with tempfile.TemporaryDirectory(prefix="mxbiflow-firmware-") as folder:
        file = Path(folder) / name
        file.write_bytes(data)
        try:
            await load(loader=request.loader, file=file, on_output=lines.put_nowait)
            result: BaseModel = Loaded()
        except FirmwareError as error:
            result = Failed(message=str(error))
    lines.put_nowait(None)
    await forwarding
    await _send(websocket, result)
    await websocket.close()
