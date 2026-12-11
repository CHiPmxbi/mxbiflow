"""Remote control of the game loop through cogmoteGO's command proxy.

The game loop registers the proxy ``mxbiflow`` with the commands of a
:class:`~mxbiflow.commands.CommandRegistry`: mxbiflow's own
(:mod:`mxbiflow.gameloop.builtin_commands`) and the experiment's.
It polls them once per frame and replies with each command's result. See
``docs/remote-control.md``.
"""

import time
from collections.abc import Callable, Sequence

from pymotego import CommandDescription, CommandProxy, HandshakeError

from ...commands import CommandRegistry
from ...utils.logger import logger

#: Proxy name the game loop registers with cogmoteGO.
PROXY_NAME = "mxbiflow"

# Commands handled per frame, so a burst never stalls rendering.
_MAX_COMMANDS_PER_POLL = 10


class RemoteControl:
    """Polls the ``mxbiflow`` command proxy and dispatches its commands.

    cogmoteGO may be missing or restart during a run: connecting is retried
    every ``retry_interval_s`` and the game loop never fails because of it.
    """

    def __init__(
        self,
        commands: CommandRegistry,
        *,
        connect: Callable[[Sequence[CommandDescription]], CommandProxy] = (
            lambda descriptions: CommandProxy(PROXY_NAME, descriptions)
        ),
        retry_interval_s: float = 5.0,
    ) -> None:
        self._commands = commands
        self._connect = connect
        self._retry_interval_s = retry_interval_s
        self._proxy: CommandProxy | None = None
        self._last_attempt: float | None = None

    def poll(self) -> None:
        """Run the commands that arrived since the last frame."""
        proxy = self._ensure_proxy()
        if proxy is None:
            return
        for _ in range(_MAX_COMMANDS_PER_POLL):
            command = proxy.get_command()
            if command is None:
                return
            reply = self._commands.dispatch(command.command, command.params)
            proxy.reply(command, reply.ok, reply.message, reply.data)

    def _ensure_proxy(self) -> CommandProxy | None:
        if self._proxy is not None:
            return self._proxy
        now = time.monotonic()
        if (
            self._last_attempt is not None
            and now - self._last_attempt < self._retry_interval_s
        ):
            return None
        first_attempt = self._last_attempt is None
        self._last_attempt = now
        try:
            self._proxy = self._connect(self._commands.describe())
        except (OSError, HandshakeError) as error:
            if first_attempt:
                logger.warning("command proxy unavailable, retrying: %s", error)
            return None
        logger.info("command proxy %s connected", PROXY_NAME)
        return self._proxy

    def close(self) -> None:
        """Close the proxy; cogmoteGO unregisters it."""
        if self._proxy is not None:
            self._proxy.close()
            self._proxy = None
