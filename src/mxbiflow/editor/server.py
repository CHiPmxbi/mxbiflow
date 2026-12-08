"""The local server behind cogforge's UI: the UI's files and its WebSockets.

It listens on 127.0.0.1 only, so other machines cannot reach it, and takes WebSocket
connections only from the UI's own origin, so no other web page the browser shows can
drive it.
"""

import logging
import socket
import webbrowser
from collections.abc import Awaitable, Callable
from importlib.metadata import version
from pathlib import Path
from urllib.parse import urlsplit

import uvicorn
from pydantic import ValidationError
from starlette.applications import Starlette
from starlette.routing import Mount, WebSocketRoute
from starlette.staticfiles import StaticFiles
from starlette.websockets import WebSocket, WebSocketDisconnect

from .boards import firmware_socket, link_socket
from .protocol import AnyRequest, Failed, Hello
from .session import RequestError, Session

logger = logging.getLogger(__name__)

#: Policy violation: the connection came from a page that is not the editor's.
_FOREIGN = 1008


class EditorError(Exception):
    """The editor cannot start, and why."""


def origins_of(url: str) -> frozenset[str]:
    """The origins a page at ``url`` connects from: as given, and with ``localhost`` and
    ``127.0.0.1`` swapped, which name the same machine."""
    parts = urlsplit(url)
    if not parts.scheme or not parts.hostname:
        raise EditorError(f'"{url}" is not a URL')
    port = f":{parts.port}" if parts.port else ""
    hosts = {parts.hostname}
    if parts.hostname in ("localhost", "127.0.0.1"):
        hosts = {"localhost", "127.0.0.1"}
    return frozenset(f"{parts.scheme}://{host}{port}" for host in hosts)


type Handler = Callable[[WebSocket], Awaitable[None]]


def create_app(*, ui: Path | None, origins: frozenset[str]) -> Starlette:
    """The editor's app: its WebSockets (``/ws``, ``/ws/link``, ``/ws/firmware``) and,
    with ``ui``, the UI's files."""
    hello = Hello(mxbiflow=version("mxbiflow")).model_dump_json(by_alias=True)

    def guarded(handler: Handler) -> Handler:
        """``handler`` for connections from the editor's own page; others are refused."""

        async def accept(websocket: WebSocket) -> None:
            origin = websocket.headers.get("origin")
            if origin not in origins:
                logger.warning("refused a connection from %s", origin or "no origin")
                await websocket.close(code=_FOREIGN)
                return
            await websocket.accept()
            await handler(websocket)

        return accept

    async def editor_socket(websocket: WebSocket) -> None:
        await websocket.send_text(hello)
        session = Session()
        try:
            while True:
                await websocket.send_text(
                    _reply(session, await websocket.receive_text())
                )
        except WebSocketDisconnect:
            pass

    routes: list[WebSocketRoute | Mount] = [
        WebSocketRoute("/ws", guarded(editor_socket)),
        WebSocketRoute("/ws/link", guarded(link_socket)),
        WebSocketRoute("/ws/firmware", guarded(firmware_socket)),
    ]
    if ui is not None:
        routes.append(Mount("/", StaticFiles(directory=ui, html=True)))
    return Starlette(routes=routes)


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
    """Serve the editor until interrupted.

    ``ui`` is a folder with cogforge's built UI; ``dev`` is the URL of cogforge's own
    development server, which serves the UI and passes ``/ws`` on to this one.
    """
    if (ui is None) == (dev is None):
        raise EditorError(
            "give the UI to serve: --ui <folder of cogforge's built UI>, or "
            "--dev <URL of cogforge's development server>"
        )
    if ui is not None and not (ui / "index.html").is_file():
        raise EditorError(
            f"{ui} has no index.html: build cogforge with `bun run build`"
        )

    sock = socket.socket(socket.AF_INET, socket.SOCK_STREAM)
    sock.setsockopt(socket.SOL_SOCKET, socket.SO_REUSEADDR, 1)
    try:
        sock.bind(("127.0.0.1", port))
    except OSError as error:
        sock.close()
        raise EditorError(f"cannot listen on 127.0.0.1:{port}: {error}") from error
    sock.listen()
    own = f"http://127.0.0.1:{sock.getsockname()[1]}"
    url = dev if dev is not None else f"{own}/"
    origins = origins_of(own) | (origins_of(dev) if dev is not None else frozenset())

    print(f"cogforge: {url}", flush=True)
    if browser:
        # Connections wait in the socket's backlog until the server takes them.
        webbrowser.open(url)
    server = uvicorn.Server(
        uvicorn.Config(create_app(ui=ui, origins=origins), log_level="warning")
    )
    server.run(sockets=[sock])
