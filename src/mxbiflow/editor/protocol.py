"""The messages between cogforge's UI and ``mxbiflow editor`` on ``/ws``: JSON text.
(The board manager's WebSockets are cogforge's own service's.)

On connecting, the editor sends ``Hello``. Then every request gets exactly one reply, in
the order the requests came: the trial as it now is (``TrialView``) or ``Failed``. Field
names are cogforge's (camelCase).
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, RootModel
from pydantic.alias_generators import to_camel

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
PROTOCOL = 3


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


type Request = Start | Advance | SetInput | Touch | Stop


class AnyRequest(
    RootModel[
        Annotated[
            Start | Advance | SetInput | Touch | Stop, Field(discriminator="kind")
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


class Failed(Message):
    """A request that could not be done, and why."""

    kind: Literal["failed"] = "failed"
    message: str
