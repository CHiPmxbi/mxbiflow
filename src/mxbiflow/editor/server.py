"""``mxbiflow editor``: cogforge's local service, with the simulator's trials behind its UI
on ``/ws``. The service itself (the UI's files, the board manager's WebSockets, listening
on 127.0.0.1 only for the UI's own origin) is cogforge's.
"""

import logging
from importlib.metadata import version
from pathlib import Path

import cogforge
from pydantic import ValidationError
from starlette.websockets import WebSocket, WebSocketDisconnect

from .protocol import AnyRequest, Failed, Hello
from .session import RequestError, Session

logger = logging.getLogger(__name__)


async def editor_socket(websocket: WebSocket) -> None:
    """One editor's trials: hello, then one reply to every request, in order."""
    hello = Hello(mxbiflow=version("mxbiflow"))
    await websocket.send_text(hello.model_dump_json(by_alias=True))
    # The project is where the editor runs: `mxbiflow editor` is run in it.
    session = Session(project=Path.cwd())
    try:
        while True:
            await websocket.send_text(_reply(session, await websocket.receive_text()))
    except WebSocketDisconnect:
        pass


def _reply(session: Session, text: str) -> str:
    try:
        reply = session.handle(AnyRequest.model_validate_json(text).root)
    except ValidationError as error:
        reply = Failed(message=f"not a request the editor knows: {error}")
    except RequestError as error:
        reply = Failed(message=str(error))
    except Exception as error:
        logger.exception("a request failed")
        reply = Failed(message=f"mxbiflow failed: {error!r}")
    return reply.model_dump_json(by_alias=True)


def serve(*, ui: Path | None, dev: str | None, port: int, browser: bool) -> None:
    """Serve cogforge with the simulator's trials until interrupted; see
    ``cogforge.serve`` for ``ui``, ``dev`` and ``port``."""
    cogforge.serve(
        ui=ui, dev=dev, port=port, browser=browser, sockets={"/ws": editor_socket}
    )
