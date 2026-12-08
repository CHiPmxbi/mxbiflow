"""Function nodes: the functions of the modules a project names, loaded and called."""

import sys
import tempfile
import textwrap
import unittest
from itertools import count
from pathlib import Path
from typing import Any

from test_flow import STAGE, made

from mxbiflow.flow import FlowAction, FlowError, Functions, load_functions, prepare
from mxbiflow.flow.functions import Port, PortType
from mxbiflow.statemachine.models import Stage

# Each test's module gets a name of its own: Python keeps the modules it imported.
_names = count()

NODES = """
from dataclasses import dataclass
from os.path import join

from mxbiflow.flow import FlowAction


@dataclass(frozen=True)
class Wait:
    reward_ms: float
    long: bool


def wait(level: int, scale: float = 2) -> Wait:
    \"\"\"The reward for a level.\"\"\"
    return Wait(reward_ms=level * 100 * scale, long=level > 2)


def promote(hit: bool) -> FlowAction:
    return FlowAction.level_up if hit else FlowAction.none


def broken(level: float) -> float:
    raise ValueError("no such level")


def lying(level: float) -> float:
    return "soon"


def listed(levels: list[int]) -> float:
    return 0


def _helper() -> float:
    return 0
"""


class Project:
    """A project in a directory of its own, with a module of flow nodes."""

    def __init__(self, test: unittest.TestCase, source: str = NODES) -> None:
        directory = tempfile.TemporaryDirectory()
        test.addCleanup(directory.cleanup)
        self.path = Path(directory.name)
        self.module = f"lab_nodes_{next(_names)}"
        test.addCleanup(sys.modules.pop, self.module, None)
        test.addCleanup(
            lambda: str(self.path) in sys.path and sys.path.remove(str(self.path))
        )
        self.write(source)
        self.name([self.module])

    def write(self, source: str) -> None:
        (self.path / f"{self.module}.py").write_text(textwrap.dedent(source))

    def name(self, modules: list[str]) -> None:
        names = ", ".join(f'"{module}"' for module in modules)
        (self.path / "pyproject.toml").write_text(
            f'[project]\nname = "lab"\n\n[tool.mxbiflow]\nflow-nodes = [{names}]\n'
        )

    def load(self) -> Functions:
        return load_functions(start=self.path)


class LoadingTests(unittest.TestCase):
    def test_public_functions_are_nodes_with_ports_from_their_annotations(
        self,
    ) -> None:
        project = Project(self)
        functions = project.load()
        self.assertEqual(functions.project, project.path)
        by_name = {function.name: function for function in functions.functions}
        # Imported and private functions are not nodes; unusable ones are problems.
        self.assertEqual(set(by_name), {"wait", "promote", "broken", "lying"})
        wait = by_name["wait"]
        self.assertEqual(wait.doc, "The reward for a level.")
        self.assertEqual(
            wait.inputs,
            (
                Port(name="level", type=PortType.number, whole=True),
                Port(name="scale", type=PortType.number, optional=True),
            ),
        )
        self.assertEqual(
            wait.outputs,
            (
                Port(name="reward_ms", type=PortType.number),
                Port(name="long", type=PortType.boolean),
            ),
        )
        self.assertEqual(
            by_name["promote"].outputs, (Port(name="action", type=PortType.action),)
        )
        self.assertEqual(
            [(p.module, p.function, p.message) for p in functions.problems],
            [
                (
                    project.module,
                    "listed",
                    (
                        'listed: parameter "levels" is not annotated'
                        " float, int, bool, str or FlowAction"
                    ),
                )
            ],
        )

    def test_all_names_the_nodes_when_a_module_has_it(self) -> None:
        project = Project(
            self,
            NODES + '\n__all__ = ["wait", "Wait", "gone"]\n',
        )
        functions = project.load()
        self.assertEqual([function.name for function in functions.functions], ["wait"])
        self.assertEqual(
            [p.message for p in functions.problems],
            ["gone is in __all__ but not in the module"],
        )

    def test_each_load_reads_the_files_again(self) -> None:
        project = Project(self)
        self.assertNotIn("later", [f.name for f in project.load().functions])
        project.write(NODES + "\n\ndef later(level: float) -> float:\n    return 1\n")
        self.assertIn("later", [f.name for f in project.load().functions])
        project.write("def later(level: float) -> float:\n    return 1\n")
        self.assertEqual([f.name for f in project.load().functions], ["later"])

    def test_what_keeps_functions_from_loading_is_a_problem(self) -> None:
        project = Project(self)
        project.name(["no_such_module"])
        functions = project.load()
        self.assertEqual(functions.functions, ())
        self.assertEqual(
            [(p.module, p.message) for p in functions.problems],
            [
                (
                    "no_such_module",
                    (
                        "cannot import it: ModuleNotFoundError: No module named"
                        " 'no_such_module'"
                    ),
                )
            ],
        )
        (project.path / "pyproject.toml").write_text(
            "[tool.mxbiflow]\nflow-nodes = 'one'\n"
        )
        [problem] = project.load().problems
        self.assertIsNone(problem.module)
        self.assertIn("flow-nodes", problem.message)

    def test_a_project_that_names_no_modules_has_no_functions(self) -> None:
        project = Project(self)
        (project.path / "pyproject.toml").write_text('[project]\nname = "lab"\n')
        functions = project.load()
        self.assertEqual((functions.functions, functions.problems), ((), ()))


class CallingTests(unittest.TestCase):
    def setUp(self) -> None:
        self.project = Project(self)
        self.functions = self.project.load()

    def node(self, name: str, id: str = "f") -> dict[str, Any]:
        return {
            "id": id,
            "kind": "function",
            "module": self.project.module,
            "name": name,
        }

    def reward(
        self,
        nodes: list[dict[str, Any]],
        edges: list[tuple[str, str, str, str]],
        stage: Stage = STAGE,
    ) -> float | str:
        prepared = prepare(
            made(nodes, edges),
            stage,
            level=3,
            memory={},
            config=None,
            functions=self.functions,
        )
        return prepared.values["reward_ms"]

    def test_a_function_is_called_with_its_inputs_by_name(self) -> None:
        level = {"id": "level", "kind": "level"}
        two = {"id": "two", "kind": "constant", "value": 3}
        into_reward = ("f", "reward_ms", "trial", "reward_ms")
        # An optional input left unconnected keeps its default.
        self.assertEqual(
            self.reward(
                [self.node("wait"), level],
                [("level", "value", "f", "level"), into_reward],
            ),
            600,
        )
        self.assertEqual(
            self.reward(
                [self.node("wait"), level, two],
                [
                    ("level", "value", "f", "level"),
                    ("two", "value", "f", "scale"),
                    into_reward,
                ],
            ),
            900,
        )

    def test_what_goes_wrong_is_an_error_of_the_node(self) -> None:
        cases: list[tuple[dict[str, Any], list[dict[str, Any]], list[Any], str]] = [
            (
                self.node("wait"),
                [{"id": "half", "kind": "constant", "value": 1.5}],
                [("half", "value", "f", "level")],
                'f: input "level" takes a whole number, not 1.5',
            ),
            (
                self.node("wait"),
                [{"id": "word", "kind": "constant", "value": "one"}],
                [("word", "value", "f", "level")],
                "f: input \"level\" takes a number, not 'one'",
            ),
            (self.node("wait"), [], [], 'f: input "level" is not connected'),
            (
                self.node("wait"),
                [{"id": "level", "kind": "level"}],
                [("level", "value", "f", "level"), ("level", "value", "f", "gone")],
                'f: wait has no input "gone"',
            ),
            (
                self.node("broken"),
                [{"id": "level", "kind": "level"}],
                [("level", "value", "f", "level")],
                "f: broken raised ValueError: no such level",
            ),
            (
                self.node("lying"),
                [{"id": "level", "kind": "level"}],
                [("level", "value", "f", "level")],
                "f: lying gave 'soon' as \"value\", not a number",
            ),
            (
                self.node("listed"),
                [],
                [],
                (
                    f"f: {self.project.module} has no function listed a node can call:"
                    ' listed: parameter "levels" is not annotated'
                    " float, int, bool, str or FlowAction"
                ),
            ),
            (
                {**self.node("wait"), "module": "elsewhere"},
                [],
                [],
                (
                    "f: the project does not name the module elsewhere for its flows"
                    " (flow-nodes in [tool.mxbiflow] of its pyproject.toml)"
                ),
            ),
        ]
        for node, nodes, edges, message in cases:
            with self.subTest(message=message):
                into = ("f", "value", "trial", "reward_ms")
                with self.assertRaises(FlowError) as raised:
                    self.reward([node, *nodes], [*edges, into])
                self.assertEqual(str(raised.exception), message)
                self.assertEqual(raised.exception.node, "f")

    def test_an_action_goes_in_and_out_as_an_action(self) -> None:
        promote = self.functions.find(self.project.module, "promote")
        self.assertEqual(promote.call({"hit": True}), {"action": "level_up"})
        self.assertEqual(promote.call({"hit": False}), {"action": FlowAction.none})


if __name__ == "__main__":
    unittest.main()
