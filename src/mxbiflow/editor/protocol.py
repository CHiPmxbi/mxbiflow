"""The messages between cogforge's UI and ``mxbiflow editor``: JSON text on WebSockets.
Field names are cogforge's (camelCase).

- ``/ws``: on connecting, the editor sends ``Hello``. Then every request gets exactly one
  reply, in the order the requests came: the trial as it now is (``TrialView``), the
  boards on USB (``Boards``) or ``Failed``.
- ``/ws/link``: one connection to one board. The UI sends ``OpenLink``, then
  ``SendLine`` for every line to the board; the editor answers ``Opened``, then
  ``LineFrom`` for every line from it, and ``Closed`` once, when it ends.
- ``/ws/firmware``: one firmware load. The UI sends ``LoadFirmware`` and then the file as
  one binary message; the editor sends the tool's ``Output`` and then ``Loaded`` or
  ``Failed``.
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel
from pydantic.alias_generators import to_camel

from ..boards import Found, Loader
from ..statemachine.host import Outcome
from ..statemachine.models import Stage
from ..statemachine.runner import (
    Edge,
    HostMark,
    Level,
    LogEntry,
    TrialError,
    Visit,
)

#: Raised whenever a message changes in a way the other side has to follow.
PROTOCOL = 2


class Message(BaseModel):
    model_config = ConfigDict(
        alias_generator=to_camel, populate_by_name=True, frozen=True, extra="forbid"
    )


class Hello(Message):
    kind: Literal["hello"] = "hello"
    mxbiflow: str
    protocol: int = PROTOCOL


# ---- requests ----------------------------------------------------------------


class Start(Message):
    """Start a trial of ``stage`` at time 0, ending the one before if it still runs."""

    kind: Literal["start"]
    stage: Stage
    values: dict[str, float | str]
    #: The input levels when the trial starts.
    inputs: dict[str, bool]


class Advance(Message):
    """Let time run to ``t``."""

    kind: Literal["advance"]
    t: float


class SetInput(Message):
    """An input changes at ``t``."""

    kind: Literal["input"]
    input: str
    high: bool
    t: float


class Touch(Message):
    """The animal touches the screen at ``(x, y)`` pixels of the machine's screen."""

    kind: Literal["touch"]
    x: float
    y: float
    t: float


class Stop(Message):
    """The host ends the trial at ``t``."""

    kind: Literal["stop"]
    t: float


class Scan(Message):
    """Look for the cagelab-2 boards on USB."""

    kind: Literal["scan"]


type Request = Start | Advance | SetInput | Touch | Stop | Scan


class AnyRequest(
    RootModel[
        Annotated[
            Start | Advance | SetInput | Touch | Stop | Scan,
            Field(discriminator="kind"),
        ]
    ]
):
    """A request of any kind, told apart by its ``kind``."""


# ---- replies -----------------------------------------------------------------


class TrialView(Message):
    """The trial as it now is."""

    kind: Literal["trial"] = "trial"
    #: The current state; ``None`` once the trial has ended.
    state: str | None
    error: TrialError | None
    #: The outcome of the last state entered that has one.
    outcome: Outcome
    values: dict[str, float | str]
    visited: list[Visit]
    now: float
    inputs: dict[str, bool]
    outputs: dict[str, bool]
    changes: list[Edge]
    levels: list[Level]
    host: list[HostMark]
    #: Timed edges still to come.
    queue: list[Edge]
    shown: list[str]
    #: Sounds playing: when they end.
    sounds: dict[str, float]
    #: The photodiode still has a flash to finish, so time has to keep running.
    flashing: bool
    log: list[LogEntry]


class Boards(Message):
    """The cagelab-2 boards on USB, from their USB strings alone."""

    kind: Literal["boards"] = "boards"
    found: list[Found]


class Failed(Message):
    """A request that could not be done, and why."""

    kind: Literal["failed"] = "failed"
    message: str


# ---- /ws/link ----------------------------------------------------------------


class SerialTarget(Message):
    kind: Literal["serial"]
    port: str


class TcpTarget(Message):
    kind: Literal["tcp"]
    #: ``host:port``.
    address: str


class OpenLink(Message):
    kind: Literal["open"]
    target: Annotated[SerialTarget | TcpTarget, Field(discriminator="kind")]


class SendLine(Message):
    kind: Literal["send"]
    line: str


class Opened(Message):
    kind: Literal["opened"] = "opened"


class LineFrom(Message):
    kind: Literal["line"] = "line"
    line: str


class Closed(Message):
    """The connection ended, and why. Nothing follows it."""

    kind: Literal["closed"] = "closed"
    reason: str


# ---- /ws/firmware ------------------------------------------------------------


class LoadFirmware(Message):
    kind: Literal["load"]
    loader: Loader
    #: The file's name; its contents follow as one binary message.
    name: str


class Output(Message):
    kind: Literal["output"] = "output"
    line: str


class Loaded(Message):
    kind: Literal["loaded"] = "loaded"
