"""The messages between cogforge's UI and ``mxbiflow editor`` on ``/ws``: JSON text.
(The board manager's WebSockets are cogforge's own service's.)

On connecting, the editor sends ``Hello``. Then every request gets exactly one reply, in
the order the requests came, or ``Failed``: a request about the trial gets the trial as it
now is (``TrialView``); ``Prepare`` and ``Decide`` evaluate a stage's flow, which keeps
nothing here (``PreparedView``, ``DecidedView``); ``LoadFunctions`` loads the functions
function nodes call (``FunctionsView``). Field names are cogforge's (camelCase).
"""

from typing import Annotated, Literal

from pydantic import BaseModel, ConfigDict, Field, JsonValue, RootModel
from pydantic.alias_generators import to_camel

from ..flow import FlowAction, Functions, StageConfig, StageFlow
from ..flow.functions import Port, PortType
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
PROTOCOL = 5

#: What every evaluated node of a flow gave, by node id and output.
type Trace = dict[str, dict[str, bool | float | str]]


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


class Prepare(Message):
    """The values of the next trial of ``stage`` from its flow, for an animal at
    ``level`` (from 1) whose flow remembers ``memory``."""

    kind: Literal["prepare"]
    stage: Stage
    flow: StageFlow
    level: int
    memory: dict[str, JsonValue]
    #: The animal's configuration of the stage, if the stage has a configuration file.
    config: StageConfig | None


class Decide(Message):
    """How the animal moves after its trial of ``stage`` that has just ended: the one
    that entered ``visited`` and was prepared with ``prepared``."""

    kind: Literal["decide"]
    stage: Stage
    flow: StageFlow
    level: int
    memory: dict[str, JsonValue]
    config: StageConfig | None
    prepared: Trace
    visited: list[Visit]


class LoadFunctions(Message):
    """Load the functions of the modules the project names for its flows again, from
    their files as they now are; ``Prepare`` and ``Decide`` call these."""

    kind: Literal["functions"]


type Request = (
    Start | Advance | SetInput | Touch | Stop | Prepare | Decide | LoadFunctions
)


class AnyRequest(
    RootModel[
        Annotated[
            Start
            | Advance
            | SetInput
            | Touch
            | Stop
            | Prepare
            | Decide
            | LoadFunctions,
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


class PreparedView(Message):
    """The next trial's values, and what the flow's nodes gave for them."""

    kind: Literal["prepared"] = "prepared"
    values: dict[str, float | str]
    trace: Trace


class DecidedView(Message):
    """How the animal moves, what the flow now remembers and what its nodes gave."""

    kind: Literal["decided"] = "decided"
    action: FlowAction
    memory: dict[str, JsonValue]
    trace: Trace


class PortView(Message):
    name: str
    type: PortType
    #: An input with a default, which may be left unconnected.
    optional: bool


class FunctionView(Message):
    module: str
    name: str
    doc: str
    inputs: list[PortView]
    outputs: list[PortView]


class ProblemView(Message):
    #: The module it is about; ``None``: the project's ``pyproject.toml``.
    module: str | None
    message: str


class FunctionsView(Message):
    """The functions function nodes can call, and what keeps others from being
    them."""

    kind: Literal["functions"] = "functions"
    #: The experiment's project the modules are named in, if one was found.
    project: str | None
    modules: list[str]
    functions: list[FunctionView]
    problems: list[ProblemView]

    @classmethod
    def of(cls, functions: Functions) -> FunctionsView:
        def ports(ports: tuple[Port, ...]) -> list[PortView]:
            return [
                PortView(name=port.name, type=port.type, optional=port.optional)
                for port in ports
            ]

        return cls(
            project=str(functions.project) if functions.project else None,
            modules=list(functions.modules),
            functions=[
                FunctionView(
                    module=function.module,
                    name=function.name,
                    doc=function.doc,
                    inputs=ports(function.inputs),
                    outputs=ports(function.outputs),
                )
                for function in functions.functions
            ],
            problems=[
                ProblemView(module=problem.module, message=problem.message)
                for problem in functions.problems
            ],
        )


class Failed(Message):
    """A request that could not be done, and why."""

    kind: Literal["failed"] = "failed"
    message: str
