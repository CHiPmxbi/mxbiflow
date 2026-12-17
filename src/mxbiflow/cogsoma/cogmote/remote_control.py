"""Remote control of the game loop through cogmoteGO's command proxy.

The game loop registers the proxy ``mxbiflow`` with the commands of a
:class:`~mxbiflow.commands.CommandRegistry`: mxbiflow's own
(:mod:`mxbiflow.gameloop.builtin_commands`) and the experiment's.
It polls them once per frame and replies with each command's result. See
``docs/remote-control.md``.
"""

from collections.abc import Callable, Sequence
from typing import Any

from pymotego import CommandDescription, CommandProxy

from ...commands import CommandRegistry, RemoteCommand

#: Proxy name the game loop registers with cogmoteGO.
PROXY_NAME = "mxbiflow"

# Commands handled per frame, so a burst never stalls rendering.
_MAX_COMMANDS_PER_POLL = 10


def open_proxy(commands: Sequence[CommandDescription]) -> CommandProxy:
    return CommandProxy(PROXY_NAME, commands)


class RemoteControl:
    """Gives the commands of the ``mxbiflow`` command proxy to mxbiflow.

    cogmoteGO may be missing or restart during a run: the proxy connects again by
    itself, and the game loop never fails because of it.
    """

    def __init__(
        self,
        commands: CommandRegistry,
        *,
        open_proxy: Callable[[Sequence[CommandDescription]], CommandProxy] = open_proxy,
    ) -> None:
        self._commands = commands
        self._open_proxy = open_proxy
        self._proxy: CommandProxy | None = None

    def poll(self) -> None:
        """Run the commands that arrived since the last frame."""
        if self._proxy is None:
            # Now, because the experiment registers its commands before the first frame.
            self._proxy = self._open_proxy(
                [describe(command) for command in self._commands.commands]
            )
        for _ in range(_MAX_COMMANDS_PER_POLL):
            command = self._proxy.get_command()
            if command is None:
                return
            reply = self._commands.dispatch(command.command, command.params)
            self._proxy.reply(command, reply.ok, reply.message, reply.data)

    def close(self) -> None:
        """Close the proxy; cogmoteGO unregisters it."""
        if self._proxy is not None:
            self._proxy.close()
            self._proxy = None


def describe(command: RemoteCommand[Any]) -> CommandDescription:
    """``command`` as cogmote shows it."""
    return CommandDescription.from_model(
        command.name,
        command.params if command.params.model_fields else None,
        title=command.title,
        description=command.description,
        confirm=command.confirm,
        stop=command.stop,
    )
