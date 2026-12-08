"""Flow nodes from the functions of Python modules, which MXBIFlow calls.

An experiment's project names the modules in its ``pyproject.toml``::

    [tool.mxbiflow]
    flow-nodes = ["twoac.nodes"]

Every public function of such a module (those its ``__all__`` names, if it has one) is a
node. Its parameters are the node's inputs, given by name: one with a default is
optional, and left unconnected keeps its default. What it returns is the node's output
``value`` (``action`` for a :class:`FlowAction`), or one output for each field of a
dataclass it returns. Parameters, returns and fields are annotated ``float``, ``int``
(a whole number), ``bool``, ``str`` or ``FlowAction``. A function that cannot be a node,
and a module that cannot be imported, is a problem the editor shows.

Each load imports the modules again, so the editor sees what their files now say (not
what the modules import themselves: those stay as first imported).
"""

import dataclasses
import importlib
import inspect
import logging
import math
import sys
import tomllib
import typing
from collections.abc import Callable, Mapping
from dataclasses import dataclass
from enum import StrEnum
from pathlib import Path
from types import ModuleType

from pydantic import BaseModel, ConfigDict, Field, ValidationError

from .models import FlowAction

logger = logging.getLogger(__name__)

type FlowValue = bool | int | float | str


class PortType(StrEnum):
    number = "number"
    boolean = "boolean"
    text = "text"
    action = "action"


_TYPES: tuple[tuple[type, PortType], ...] = (
    (float, PortType.number),
    (int, PortType.number),
    (bool, PortType.boolean),
    (str, PortType.text),
    (FlowAction, PortType.action),
)
_ANNOTATED = "float, int, bool, str or FlowAction"


@dataclass(frozen=True, kw_only=True)
class Port:
    name: str
    type: PortType
    #: An input with a default, which may be left unconnected.
    optional: bool = False
    #: A number that has to be whole: an ``int``.
    whole: bool = False


class FunctionError(Exception):
    """A function a node cannot call, or a call that went wrong; the message says why."""


@dataclass(frozen=True, kw_only=True)
class FlowFunction:
    module: str
    name: str
    doc: str
    inputs: tuple[Port, ...]
    outputs: tuple[Port, ...]
    function: Callable[..., object]
    #: Whether it returns a dataclass, whose fields are the outputs.
    fields: bool

    def call(self, inputs: Mapping[str, FlowValue]) -> dict[str, FlowValue]:
        """What the function gives for ``inputs``, by input name; those not given keep
        their defaults."""
        arguments = {
            port.name: _argument(port, inputs[port.name])
            for port in self.inputs
            if port.name in inputs
        }
        try:
            result = self.function(**arguments)
        except Exception as error:
            logger.warning("%s.%s raised", self.module, self.name, exc_info=True)
            raise FunctionError(f"{self.name} raised {_said(error)}") from error
        if not self.fields:
            port = self.outputs[0]
            return {port.name: self._returned(port, result)}
        if not dataclasses.is_dataclass(result) or isinstance(result, type):
            raise FunctionError(f"{self.name} returned {result!r}, not a dataclass")
        return {
            port.name: self._returned(port, getattr(result, port.name, None))
            for port in self.outputs
        }

    def _returned(self, port: Port, value: object) -> FlowValue:
        match port.type:
            case PortType.boolean if isinstance(value, bool):
                return value
            case PortType.number if (
                isinstance(value, (int, float))
                and not isinstance(value, bool)
                and math.isfinite(value)
            ):
                return value
            case PortType.text if isinstance(value, str):
                return str(value)
            case PortType.action if isinstance(value, str) and value in FlowAction:
                return FlowAction(value).value
            case _:
                pass
        raise FunctionError(
            f'{self.name} gave {value!r} as "{port.name}", not a {port.type}'
        )


@dataclass(frozen=True, kw_only=True)
class Problem:
    #: The module it is about; ``None``: the project's ``pyproject.toml``.
    module: str | None
    #: The function it is about; ``None``: the whole module.
    function: str | None
    message: str


@dataclass(frozen=True, kw_only=True)
class Functions:
    """The functions of the modules a project names for its flows."""

    #: The experiment's project: the nearest directory with a ``pyproject.toml``.
    project: Path | None
    #: The modules the project names.
    modules: tuple[str, ...]
    functions: tuple[FlowFunction, ...]
    problems: tuple[Problem, ...]

    def find(self, module: str, name: str) -> FlowFunction:
        """The function a node names, or a :class:`FunctionError` saying why there is
        none."""
        for function in self.functions:
            if function.module == module and function.name == name:
                return function
        if module not in self.modules:
            raise FunctionError(
                f"the project does not name the module {module} for its flows"
                " (flow-nodes in [tool.mxbiflow] of its pyproject.toml)"
            )
        why = [
            problem.message
            for problem in self.problems
            if problem.module == module and problem.function in (None, name)
        ]
        raise FunctionError(
            f"{module} has no function {name} a node can call"
            + (f": {'; '.join(why)}" if why else "")
        )


NO_FUNCTIONS = Functions(project=None, modules=(), functions=(), problems=())


class _Settings(BaseModel):
    model_config = ConfigDict(extra="forbid", frozen=True)

    flow_nodes: list[str] = Field(default=[], alias="flow-nodes")


class _Tool(BaseModel):
    mxbiflow: _Settings = _Settings()


class _Pyproject(BaseModel):
    tool: _Tool = _Tool()


def load_functions(*, start: Path) -> Functions:
    """The functions of the modules the project at ``start``, or above it, names; the
    modules are imported again."""
    project = next(
        (
            path
            for path in (start, *start.parents)
            if (path / "pyproject.toml").is_file()
        ),
        None,
    )
    if project is None:
        return _problem(None, f"no pyproject.toml in {start} or above it")
    try:
        with (project / "pyproject.toml").open("rb") as file:
            settings = _Pyproject.model_validate(tomllib.load(file)).tool.mxbiflow
    except (OSError, tomllib.TOMLDecodeError, ValidationError) as error:
        return _problem(project, f"{project / 'pyproject.toml'}: {error}")
    # The project's own modules are imported from it, as Python run there would.
    if str(project) not in sys.path:
        sys.path.insert(0, str(project))
    importlib.invalidate_caches()
    functions: list[FlowFunction] = []
    problems: list[Problem] = []
    for name in settings.flow_nodes:
        # Imported anew, not reloaded: a reload keeps the names the file no longer has.
        sys.modules.pop(name, None)
        try:
            module = importlib.import_module(name)
        except Exception as error:
            logger.warning("cannot import %s", name, exc_info=True)
            problems.append(
                Problem(
                    module=name,
                    function=None,
                    message=f"cannot import it: {_said(error)}",
                )
            )
            continue
        for function_name, function in _public(module, problems):
            described = _describe(module.__name__, function_name, function)
            if isinstance(described, str):
                problems.append(
                    Problem(module=name, function=function_name, message=described)
                )
            else:
                functions.append(described)
    return Functions(
        project=project,
        modules=tuple(settings.flow_nodes),
        functions=tuple(functions),
        problems=tuple(problems),
    )


def _problem(project: Path | None, message: str) -> Functions:
    return Functions(
        project=project,
        modules=(),
        functions=(),
        problems=(Problem(module=None, function=None, message=message),),
    )


def _public(
    module: ModuleType, problems: list[Problem]
) -> list[tuple[str, Callable[..., object]]]:
    """The functions of a module that are nodes: those its ``__all__`` names, or those it
    defines whose names do not start with ``_``."""
    exported: list[str] | None = getattr(module, "__all__", None)
    if exported is None:
        return [
            (name, value)
            for name, value in vars(module).items()
            if inspect.isfunction(value)
            and value.__module__ == module.__name__
            and not name.startswith("_")
        ]
    found: list[tuple[str, Callable[..., object]]] = []
    for name in exported:
        if not hasattr(module, name):
            problems.append(
                Problem(
                    module=module.__name__,
                    function=name,
                    message=f"{name} is in __all__ but not in the module",
                )
            )
            continue
        value = getattr(module, name)
        if inspect.isfunction(value):
            found.append((name, value))
    return found


def _port(name: str, annotation: object, *, optional: bool = False) -> Port | None:
    kind = next((kind for known, kind in _TYPES if annotation is known), None)
    if kind is None:
        return None
    return Port(name=name, type=kind, optional=optional, whole=annotation is int)


def _describe(
    module: str, name: str, function: Callable[..., object]
) -> FlowFunction | str:
    """A function as a node, or why it cannot be one."""
    hints = _hints(function)
    if isinstance(hints, Exception):
        return f"{name}: its annotations cannot be read: {_said(hints)}"
    inputs: list[Port] = []
    for parameter in inspect.signature(function).parameters.values():
        if parameter.kind not in (
            inspect.Parameter.POSITIONAL_OR_KEYWORD,
            inspect.Parameter.KEYWORD_ONLY,
        ):
            return (
                f'{name}: parameter "{parameter.name}": a node gives its inputs by name'
            )
        port = _port(
            parameter.name,
            hints.get(parameter.name),
            optional=parameter.default is not inspect.Parameter.empty,
        )
        if port is None:
            return f'{name}: parameter "{parameter.name}" is not annotated {_ANNOTATED}'
        inputs.append(port)
    returned = hints.get("return")
    if isinstance(returned, type) and dataclasses.is_dataclass(returned):
        field_hints = _hints(returned)
        if isinstance(field_hints, Exception):
            return f"{name}: the annotations of {returned.__name__} cannot be read: {_said(field_hints)}"
        outputs: list[Port] = []
        for field in dataclasses.fields(returned):
            port = _port(field.name, field_hints.get(field.name))
            if port is None:
                return (
                    f'{name}: field "{field.name}" of {returned.__name__}'
                    f" is not annotated {_ANNOTATED}"
                )
            outputs.append(port)
        if not outputs:
            return f"{name}: {returned.__name__} has no fields"
        fields = True
    else:
        port = _port("action" if returned is FlowAction else "value", returned)
        if port is None:
            return f"{name}: its return is not annotated {_ANNOTATED}, or a dataclass of them"
        outputs = [port]
        fields = False
    return FlowFunction(
        module=module,
        name=name,
        doc=inspect.getdoc(function) or "",
        inputs=tuple(inputs),
        outputs=tuple(outputs),
        function=function,
        fields=fields,
    )


def _said(error: Exception) -> str:
    return f"{type(error).__name__}: {error}"


def _hints(owner: object) -> dict[str, object] | Exception:
    try:
        return typing.get_type_hints(owner)
    except Exception as error:
        logger.warning("cannot read the annotations of %r", owner, exc_info=True)
        return error


def _argument(port: Port, value: FlowValue) -> object:
    """An input's value as its parameter takes it."""
    match port.type:
        case PortType.boolean if isinstance(value, bool):
            return value
        case PortType.number if isinstance(value, (int, float)) and not isinstance(
            value, bool
        ):
            if not port.whole:
                return value
            if float(value).is_integer():
                return int(value)
            raise FunctionError(
                f'input "{port.name}" takes a whole number, not {value!r}'
            )
        case PortType.text if isinstance(value, str):
            return value
        case PortType.action if isinstance(value, str) and value in FlowAction:
            return FlowAction(value)
        case _:
            pass
    raise FunctionError(f'input "{port.name}" takes a {port.type}, not {value!r}')
