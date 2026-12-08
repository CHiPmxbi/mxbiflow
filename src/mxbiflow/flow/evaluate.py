"""Evaluating a flow: the next trial's values, and how the animal moves after a trial.

Each node is evaluated at most once, backwards from where the graph ends: the Trial node
for the next trial's values, the Move node after a trial. What the nodes gave is the
trace; what they remember from trial to trial is the memory, kept by the caller and given
back each time.
"""

import math
import random
import re
from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Literal

from pydantic import BaseModel, ConfigDict, JsonValue, ValidationError

from ..statemachine.models import Stage
from ..statemachine.runner import Values, default_values
from ..statemachine.validate import value_problems
from .functions import NO_FUNCTIONS, FlowValue, FunctionError, Functions
from .models import (
    ChanceNode,
    ChoiceNode,
    CompareNode,
    ConfigNode,
    ConstantNode,
    FirstNode,
    FlowAction,
    FormatNode,
    FunctionNode,
    LevelNode,
    LogicNode,
    MatchNode,
    MathNode,
    MoveNode,
    PickNode,
    RandomIntNode,
    RateSettleNode,
    SelectNode,
    StageFlow,
    TableNode,
    TallyNode,
    TrialNode,
    WhenNode,
)

type Node = (
    LevelNode
    | ConstantNode
    | ChanceNode
    | ConfigNode
    | RandomIntNode
    | TableNode
    | ChoiceNode
    | PickNode
    | CompareNode
    | MathNode
    | LogicNode
    | MatchNode
    | SelectNode
    | FormatNode
    | TallyNode
    | RateSettleNode
    | WhenNode
    | FirstNode
    | FunctionNode
    | TrialNode
    | MoveNode
)
type RowsNode = TableNode | ChoiceNode | PickNode
type Outputs = dict[str, FlowValue]
#: What every evaluated node gave, by node id and output.
type Trace = dict[str, Outputs]
#: What the nodes remember from trial to trial, by node id.
type Memory = dict[str, JsonValue]
#: The kinds of value an input takes: ``scalar`` takes a number, text or true/false.
type PortType = Literal["number", "boolean", "text", "scalar"]
type Outcome = Literal["correct", "incorrect", "miss"]

#: What a trial gives the graph, besides the state its outcome is that of.
TRIAL_OUTCOMES: tuple[Outcome, ...] = ("correct", "incorrect", "miss")
_NAME = re.compile(r"\{([A-Za-z_][A-Za-z0-9_]*)\}")


class FlowError(Exception):
    """A flow that cannot give what is asked of it, and the node where it stopped."""

    def __init__(self, node: str, message: str) -> None:
        super().__init__(f"{node}: {message}")
        self.node = node


class StageConfig(BaseModel):
    """One animal's configuration of a stage: its settings, and its levels from level 1."""

    model_config = ConfigDict(frozen=True, extra="forbid")

    fields: dict[str, bool | float | str]
    levels: list[dict[str, bool | float | str]]


@dataclass(frozen=True)
class Ended:
    """What the graph sees of the trial that has just ended."""

    outcome: Outcome
    #: The state the outcome is that of: the last one entered that has an outcome.
    state: str


@dataclass(frozen=True)
class Prepared:
    values: Values
    trace: Trace


@dataclass(frozen=True)
class Decided:
    action: FlowAction
    memory: Memory
    trace: Trace


class _Tally(BaseModel):
    level: int
    hits: list[bool]


class _Settle(BaseModel):
    level: int
    trials: int
    counted: int
    hits: int


def text(value: FlowValue) -> str:
    """A value as cogforge writes it: true or false, a whole number without a point."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, float) and value.is_integer():
        return str(int(value))
    return str(value)


def ended(stage: Stage, visited: Sequence[str]) -> Ended | None:
    """The outcome of a trial that entered ``visited``, from the last of them that has
    one; ``None`` if none has."""
    for state in reversed(visited):
        outcome = stage.outcomes.get(state)
        if outcome is not None:
            return Ended(outcome=outcome.value, state=state)
    return None


def prepare(
    flow: StageFlow,
    stage: Stage,
    *,
    level: int,
    memory: Memory,
    config: StageConfig | None,
    functions: Functions = NO_FUNCTIONS,
    draw: Callable[[], float] = random.random,
) -> Prepared:
    """The next trial's values: the machine's defaults, with what leads into the Trial
    node. Values the machine cannot take are an error, as is a flow that cannot run.
    ``functions`` are those function nodes call."""
    evaluation = _Evaluation(
        flow,
        stage,
        level=level,
        memory=memory,
        config=config,
        functions=functions,
        ended=None,
        draw=draw,
    )
    trial = _only(flow, TrialNode, "trial")
    values: Values = {**default_values(stage.machine), **evaluation.end_inputs(trial)}
    # A true or false is no parameter's value: it is one of these problems too.
    problems = value_problems(stage.machine, values)
    if problems:
        raise FlowError(trial.id, "; ".join(problems))
    return Prepared(values=values, trace=evaluation.trace)


def decide(
    flow: StageFlow,
    stage: Stage,
    *,
    level: int,
    memory: Memory,
    config: StageConfig | None,
    ended: Ended,
    prepared: Trace,
    functions: Functions = NO_FUNCTIONS,
    draw: Callable[[], float] = random.random,
) -> Decided:
    """How the animal moves after the trial that has just ended. ``prepared`` is what the
    nodes gave when the trial was prepared: a coin tossed before the trial is the same
    coin after it. ``memory`` is left as it is; the result holds the new one."""
    evaluation = _Evaluation(
        flow,
        stage,
        level=level,
        memory=memory,
        config=config,
        functions=functions,
        ended=ended,
        draw=draw,
        given=prepared,
    )
    move = _only(flow, MoveNode, "move")
    action = evaluation.end_inputs(move).get("action", FlowAction.none.value)
    if not isinstance(action, str) or action not in FlowAction:
        raise FlowError(move.id, f'input "action" is not an action: {text(action)}')
    return Decided(
        action=FlowAction(action), memory=evaluation.memory, trace=evaluation.trace
    )


def _only[N: TrialNode | MoveNode](flow: StageFlow, kind: type[N], name: str) -> N:
    found = [node for node in flow.nodes if isinstance(node, kind)]
    if len(found) != 1:
        raise FlowError(name, f'needs exactly one "{name}" node')
    return found[0]


class _Evaluation:
    """One evaluation of a flow, backwards from where it ends."""

    def __init__(
        self,
        flow: StageFlow,
        stage: Stage,
        *,
        level: int,
        memory: Mapping[str, JsonValue],
        config: StageConfig | None,
        functions: Functions,
        ended: Ended | None,
        draw: Callable[[], float],
        given: Mapping[str, Outputs] | None = None,
    ) -> None:
        self.flow = flow
        self.stage = stage
        self.level = level
        self.memory = dict(memory)
        self.config = config
        self.functions = functions
        self.ended = ended
        self.draw = draw
        self.trace = {node: dict(outputs) for node, outputs in (given or {}).items()}
        self._visiting: set[str] = set()
        self._nodes = {node.id: node for node in flow.nodes}

    def end_inputs(self, end: TrialNode | MoveNode) -> Outputs:
        """What is connected into where the graph ends."""
        names = (
            [parameter.name for parameter in self.stage.machine.parameters]
            if isinstance(end, TrialNode)
            else ["action"]
        )
        inputs: Outputs = {}
        for name in names:
            value = self._input(end, name)
            if value is not None:
                inputs[name] = value
        return inputs

    # ---- inputs ------------------------------------------------------------------

    def _input(self, node: Node, port: str) -> FlowValue | None:
        edge = next(
            (e for e in self.flow.edges if e.to == node.id and e.input == port), None
        )
        if edge is None:
            return None
        source = self._nodes.get(edge.from_)
        if source is None:
            raise FlowError(node.id, f'input "{port}" comes from a missing node')
        value = self._outputs(source).get(edge.port)
        if value is None:
            raise FlowError(node.id, f'"{edge.from_}" has no output "{edge.port}"')
        return value

    def _need(self, node: Node, port: str, kind: PortType) -> FlowValue:
        value = self._input(node, port)
        if value is None:
            raise FlowError(node.id, f'input "{port}" is not connected')
        if kind != "scalar" and _type_of(value) != kind:
            raise FlowError(node.id, f'input "{port}" is not a {kind}')
        return value

    def _number(self, node: Node, port: str) -> float:
        value = self._need(node, port, "number")
        assert isinstance(value, (int, float))
        return value

    def _boolean(self, node: Node, port: str) -> bool:
        return self._need(node, port, "boolean") is True

    def _field(self, node: Node, name: str, own: float) -> float:
        """A field, or what its input of the same name gives when connected."""
        value = self._input(node, name)
        if value is None:
            return own
        if _type_of(value) != "number":
            raise FlowError(node.id, f'input "{name}" is not a number')
        assert isinstance(value, (int, float))
        return value

    def _row(self, node: RowsNode, index: float, what: str) -> Outputs:
        # A row the node does not have is an error, never the nearest one.
        if not index.is_integer() or not 0 <= index < len(node.rows):
            raise FlowError(node.id, f"no row for {what}")
        values = node.rows[int(index)]
        row: Outputs = {}
        for column, name in enumerate(node.names):
            if column >= len(values):
                raise FlowError(node.id, f'no value of "{name}" for {what}')
            row[name] = values[column]
        return row

    # ---- nodes -------------------------------------------------------------------

    def _outputs(self, node: Node) -> Outputs:
        done = self.trace.get(node.id)
        if done is not None:
            return done
        if node.id in self._visiting:
            raise FlowError(node.id, "the graph has a loop")
        self._visiting.add(node.id)
        result = self._compute(node)
        self._visiting.discard(node.id)
        self.trace[node.id] = result
        return result

    def _compute(self, node: Node) -> Outputs:
        match node:
            case LevelNode():
                return {"value": self.level}
            case ConstantNode():
                return {"value": node.value}
            case ChanceNode():
                probability = self._field(node, "probability", node.probability)
                if not 0 <= probability <= 1:
                    raise FlowError(
                        node.id, f"the chance {text(probability)} is not from 0 to 1"
                    )
                return {"value": self.draw() < probability}
            case ConfigNode():
                return self._config(node)
            case RandomIntNode():
                low = math.ceil(self._field(node, "min", node.min))
                high = math.floor(self._field(node, "max", node.max))
                if high < low:
                    raise FlowError(node.id, "no whole number from min to max")
                return {"value": low + math.floor(self.draw() * (high - low + 1))}
            case MathNode():
                return {"value": self._math(node)}
            case LogicNode():
                a = self._boolean(node, "a")
                if node.op == "not":
                    return {"result": not a}
                b = self._boolean(node, "b")
                return {"result": a and b if node.op == "and" else a or b}
            case MatchNode():
                return {
                    "result": text(self._need(node, "value", "scalar")) in node.values
                }
            case SelectNode():
                condition = self._boolean(node, "condition")
                kind: PortType = "text" if node.type == "text" else "number"
                return {"value": self._need(node, "yes" if condition else "no", kind)}
            case FormatNode():
                value = _NAME.sub(
                    lambda name: text(self._need(node, name[1], "scalar")),
                    node.template,
                )
                return {"value": value}
            case TableNode():
                level = self._number(node, "level")
                return self._row(node, level - 1, f"level {text(level)}")
            case ChoiceNode():
                index = math.floor(self.draw() * len(node.rows))
                return self._row(node, index, f"row {index + 1}")
            case PickNode():
                condition = self._boolean(node, "condition")
                return self._row(node, 0 if condition else 1, text(condition))
            case CompareNode():
                return {
                    "result": _compare(
                        node.op.value, self._number(node, "value"), node.value
                    )
                }
            case TallyNode():
                return self._tally(node)
            case RateSettleNode():
                return self._settle(node)
            case WhenNode():
                condition = self._boolean(node, "condition")
                return {"action": node.action.value if condition else "none"}
            case FirstNode():
                a = self._need(node, "a", "text")
                return {"action": a if a != "none" else self._need(node, "b", "text")}
            case FunctionNode():
                return self._function(node)
            case TrialNode():
                if self.ended is None:
                    raise FlowError(node.id, "no trial has ended")
                outputs: Outputs = {
                    name: self.ended.outcome == name for name in TRIAL_OUTCOMES
                }
                return {**outputs, "state": self.ended.state}
            case MoveNode():
                return {}

    def _config(self, node: ConfigNode) -> Outputs:
        if self.config is None:
            raise FlowError(node.id, "the stage has no configuration file")
        fields, levels = self.config.fields, self.config.levels
        if not levels:
            return dict(fields)
        level = self._number(node, "level")
        if not float(level).is_integer() or not 1 <= level <= len(levels):
            raise FlowError(node.id, f"the configuration has no level {text(level)}")
        # A value a level does not have is an error when used, never another level's.
        return {**fields, "level_count": len(levels), **levels[int(level) - 1]}

    def _function(self, node: FunctionNode) -> Outputs:
        try:
            function = self.functions.find(node.module, node.name)
        except FunctionError as error:
            raise FlowError(node.id, str(error)) from error
        names = {port.name for port in function.inputs}
        # A connection into an input the function no longer has: the file changed.
        for edge in self.flow.edges:
            if edge.to == node.id and edge.input not in names:
                raise FlowError(node.id, f'{function.name} has no input "{edge.input}"')
        inputs: Outputs = {}
        for port in function.inputs:
            value = self._input(node, port.name)
            if value is not None:
                inputs[port.name] = value
            elif not port.optional:
                raise FlowError(node.id, f'input "{port.name}" is not connected')
        try:
            return function.call(inputs)
        except FunctionError as error:
            raise FlowError(node.id, str(error)) from error

    def _math(self, node: MathNode) -> float:
        a = self._field(node, "a", node.a)
        b = self._field(node, "b", node.b)
        match node.op.value:
            case "+":
                return a + b
            case "-":
                return a - b
            case "*":
                return a * b
            case "/":
                if b == 0:
                    raise FlowError(node.id, "division by zero")
                return a / b
            case "min":
                return min(a, b)
            case _:
                return max(a, b)

    def _remembered[M: BaseModel](self, node: Node, model: type[M]) -> M | None:
        before = self.memory.get(node.id)
        if before is None:
            return None
        try:
            return model.model_validate(before)
        except ValidationError as error:
            raise FlowError(
                node.id, f"what it remembers is garbled: {error}"
            ) from error

    def _tally(self, node: TallyNode) -> Outputs:
        hit = self._boolean(node, "hit")
        before = self._remembered(node, _Tally)
        hits = [*(before.hits if before and before.level == self.level else []), hit]
        if node.window is not None:
            hits = hits[-node.window.root :]
        self.memory[node.id] = _Tally(level=self.level, hits=hits).model_dump()
        return {"trials": len(hits), "rate": sum(hits) / len(hits)}

    def _settle(self, node: RateSettleNode) -> Outputs:
        """mxbiflow's settlement by rate; see cogforge's ``rate_settle`` node."""
        hit = self._boolean(node, "hit")
        counts = self._input(node, "counted") is None or self._boolean(node, "counted")
        levels = self._field(node, "levels", node.levels)
        min_trials = self._field(node, "minTrials", node.min_trials)
        up_rate = self._field(node, "upRate", node.up_rate)
        down_rate = self._field(node, "downRate", node.down_rate)
        before = self._remembered(node, _Settle)
        same = (
            before
            if before is not None and before.level == self.level
            else _Settle(level=self.level, trials=0, counted=0, hits=0)
        )
        trials = same.trials + 1
        counted = same.counted + (1 if counts else 0)
        hits = same.hits + (1 if counts and hit else 0)
        rate = hits / counted if counted > 0 else 0
        action = FlowAction.none
        if trials >= min_trials:
            if rate >= up_rate:
                action = (
                    FlowAction.level_up
                    if self.level < levels
                    else FlowAction.next_stage
                    if node.onward
                    else FlowAction.none
                )
            elif node.down and rate <= down_rate:
                action = (
                    FlowAction.level_down if self.level > 1 else FlowAction.prev_stage
                )
        # A move starts the count again, also when the animal comes back to this level.
        self.memory[node.id] = (
            _Settle(level=self.level, trials=trials, counted=counted, hits=hits)
            if action == FlowAction.none
            else _Settle(level=0, trials=0, counted=0, hits=0)
        ).model_dump()
        return {"action": action.value, "trials": trials, "rate": rate}


def _type_of(value: FlowValue) -> PortType:
    if isinstance(value, bool):
        return "boolean"
    if isinstance(value, str):
        return "text"
    return "number"


def _compare(op: str, value: float, bound: float) -> bool:
    match op:
        case ">=":
            return value >= bound
        case ">":
            return value > bound
        case "<=":
            return value <= bound
        case "<":
            return value < bound
        case _:
            return value == bound
