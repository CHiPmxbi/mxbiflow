"""A stage's flow, evaluated as cogforge's stage-flow prototype draws it.

The fixtures are cogforge's examples (``src/model/flow-example.ts`` and
``flow-example-2ac.ts`` on its ``stage-flow`` branch), written out as JSON: a stage with
its flow, and the 2AC stages with their flows and default configurations. The 2AC flows
call a function of ``mxbiflow.flow.examples``, which mxbiflow's own ``pyproject.toml``
names.
"""

import json
import unittest
from collections.abc import Callable
from pathlib import Path
from typing import Any

from mxbiflow.flow import (
    Decided,
    Ended,
    FlowAction,
    FlowError,
    Memory,
    StageConfig,
    StageFlow,
    decide,
    ended,
    load_functions,
    prepare,
)
from mxbiflow.flow.evaluate import Outcome
from mxbiflow.flow.examples import whole_tone_units
from mxbiflow.flow.models import RateSettleNode, TableNode
from mxbiflow.statemachine.models import Stage
from mxbiflow.statemachine.runner import default_values

FIXTURES = Path(__file__).parent / "fixtures" / "flows"
EXAMPLE: dict[str, Any] = json.loads((FIXTURES / "two_pictures.json").read_text())
STAGE = Stage.model_validate(EXAMPLE["stage"])
FLOW = StageFlow.model_validate(EXAMPLE["flow"])
TWO_AC: dict[str, Any] = json.loads((FIXTURES / "2ac.json").read_text())
FUNCTIONS = load_functions(start=Path(__file__).parent)


def dice(*numbers: float) -> Callable[[], float]:
    """Random numbers given in turn."""
    index = 0

    def draw() -> float:
        nonlocal index
        number = numbers[index % len(numbers)]
        index += 1
        return number

    return draw


def made(
    nodes: list[dict[str, Any]], edges: list[tuple[str, str, str, str]]
) -> StageFlow:
    """A flow with a Trial and a Move node besides ``nodes``; edges as (from, port, to, input)."""
    return StageFlow.model_validate(
        {
            "nodes": [
                {"id": "trial", "kind": "trial"},
                {"id": "move", "kind": "move"},
                *nodes,
            ],
            "edges": [
                {"from": a, "port": port, "to": b, "input": input}
                for a, port, b, input in edges
            ],
            "layout": {},
        }
    )


def after(outcome: Outcome) -> Ended:
    return Ended(outcome=outcome, state=outcome)


class ExampleFlowTests(unittest.TestCase):
    def test_before_a_trial_one_draw_sets_the_side_and_the_level_its_row(self) -> None:
        # The first number draws the side's row, the second the cue's pitch.
        left = prepare(
            FLOW, STAGE, level=1, memory={}, config=None, draw=dice(0.1, 0.5)
        )
        self.assertEqual(
            left.values,
            {
                "on_left": "reward",
                "on_right": "error",
                "reward_ms": 50,
                "choice_ms": 10000,
                "a_x": 0.25,
                "b_x": 0.75,
                "cue_hz": 9500,
            },
        )
        right = prepare(FLOW, STAGE, level=3, memory={}, config=None, draw=dice(0.9, 0))
        self.assertEqual(
            right.values,
            {
                "on_left": "error",
                "on_right": "reward",
                "reward_ms": 80,
                "choice_ms": 3000,
                "a_x": 0.75,
                "b_x": 0.25,
                "cue_hz": 8000,
            },
        )
        # One row was drawn, although four inputs read it; nothing after the trial ran.
        self.assertEqual(
            left.trace["side"],
            {"on_left": "reward", "on_right": "error", "a_x": 0.25, "b_x": 0.75},
        )
        self.assertEqual(sorted(left.trace), ["cue_hz", "level", "levels", "side"])

    def test_a_level_the_table_does_not_have_is_an_error(self) -> None:
        with self.assertRaises(FlowError) as raised:
            prepare(FLOW, STAGE, level=4, memory={}, config=None)
        self.assertEqual(str(raised.exception), "levels: no row for level 4")
        self.assertEqual(raised.exception.node, "levels")

    def test_after_a_trial_the_stage_counts_and_moves_the_animal_by_the_rate(
        self,
    ) -> None:
        memory: Memory = {}

        def actions(*trials: tuple[Outcome, int]) -> list[str]:
            nonlocal memory
            got: list[str] = []
            for outcome, level in trials:
                decided = decide(
                    FLOW,
                    STAGE,
                    level=level,
                    memory=memory,
                    config=None,
                    ended=after(outcome),
                    prepared={},
                    draw=dice(0),
                )
                memory = decided.memory
                got.append(decided.action.value)
            return got

        self.assertEqual(actions(("correct", 1), ("correct", 1)), ["none", "none"])
        # Three trials, all correct. The node says what it counted.
        third = decide(
            FLOW,
            STAGE,
            level=1,
            memory=memory,
            config=None,
            ended=after("correct"),
            prepared={},
        )
        memory = third.memory
        self.assertEqual(third.action, FlowAction.level_up)
        self.assertEqual(
            third.trace["settle"], {"action": "level_up", "trials": 3, "rate": 1}
        )
        self.assertEqual(
            third.trace["trial"],
            {"correct": True, "incorrect": False, "miss": False, "state": "correct"},
        )
        # The count starts again at the new level.
        self.assertEqual(
            actions(("incorrect", 2), ("incorrect", 2), ("incorrect", 2)),
            ["none", "none", "level_down"],
        )
        # One of three is neither rate.
        self.assertEqual(
            actions(("correct", 1), ("incorrect", 1), ("miss", 1)), ["none"] * 3
        )
        # From the last level the way up is the next stage.
        self.assertEqual(
            actions(("correct", 3), ("correct", 3), ("correct", 3)),
            ["none", "none", "next_stage"],
        )

    def test_what_was_drawn_before_the_trial_is_the_same_after_it(self) -> None:
        before = prepare(
            FLOW, STAGE, level=1, memory={}, config=None, draw=dice(0.9, 0)
        )
        memory: Memory = {}
        later = decide(
            FLOW,
            STAGE,
            level=1,
            memory=memory,
            config=None,
            ended=after("correct"),
            prepared=before.trace,
            draw=dice(0.1),
        )
        self.assertEqual(later.trace["side"], before.trace["side"])
        # The memory given is left as it is.
        self.assertEqual(memory, {})


class NodeTests(unittest.TestCase):
    def test_a_tally_counts_at_the_current_level_and_feeds_a_comparison(self) -> None:
        flow = made(
            [
                {"id": "tally", "kind": "tally", "window": None},
                {"id": "compare", "kind": "compare", "op": ">=", "value": 2},
                {"id": "when", "kind": "when", "action": "level_up"},
            ],
            [
                ("trial", "correct", "tally", "hit"),
                ("tally", "trials", "compare", "value"),
                ("compare", "result", "when", "condition"),
                ("when", "action", "move", "action"),
            ],
        )

        def run(memory: Memory, outcome: Outcome, level: int = 1) -> Decided:
            return decide(
                flow,
                STAGE,
                level=level,
                memory=memory,
                config=None,
                ended=after(outcome),
                prepared={},
            )

        first = run({}, "correct")
        self.assertEqual(first.action, FlowAction.none)
        self.assertEqual(first.trace["tally"], {"trials": 1, "rate": 1})
        second = run(first.memory, "miss")
        self.assertEqual(second.action, FlowAction.level_up)
        self.assertEqual(second.trace["tally"], {"trials": 2, "rate": 0.5})
        # Another level: the count starts again.
        other = run(second.memory, "correct", level=2)
        self.assertEqual(other.trace["tally"], {"trials": 1, "rate": 1})

    def test_pick_gives_its_first_row_when_the_condition_holds(self) -> None:
        flow = made(
            [
                {"id": "chance", "kind": "chance", "probability": 0.5},
                {
                    "id": "pick",
                    "kind": "pick",
                    "names": ["on_left", "a_x"],
                    "rows": [["reward", 0.25], ["error", 0.75]],
                },
            ],
            [
                ("chance", "value", "pick", "condition"),
                ("pick", "on_left", "trial", "on_left"),
                ("pick", "a_x", "trial", "a_x"),
            ],
        )
        for draw, side, x in ((0.4, "reward", 0.25), (0.6, "error", 0.75)):
            values = prepare(
                flow, STAGE, level=1, memory={}, config=None, draw=dice(draw)
            ).values
            self.assertEqual((values["on_left"], values["a_x"]), (side, x))

    def test_text_writes_whole_numbers_without_a_point(self) -> None:
        flow = made(
            [
                {"id": "level", "kind": "level"},
                {"id": "half", "kind": "math", "op": "/", "a": 6, "b": 4},
                {"id": "whole", "kind": "math", "op": "*", "a": 2, "b": 1.5},
                {"id": "name", "kind": "format", "template": "{level}_{half}_{whole}"},
            ],
            [
                ("level", "value", "name", "level"),
                ("half", "value", "name", "half"),
                ("whole", "value", "name", "whole"),
                ("name", "value", "trial", "on_left"),
            ],
        )
        with self.assertRaises(FlowError) as raised:
            prepare(flow, STAGE, level=2, memory={}, config=None)
        # "2_1.5_3" is no state of the machine: the trial node says so.
        self.assertEqual(str(raised.exception), 'trial: on_left: no state "2_1.5_3"')

    def test_a_value_the_machine_cannot_take_is_an_error(self) -> None:
        flow = made(
            [{"id": "coin", "kind": "chance", "probability": 1}],
            [("coin", "value", "trial", "reward_ms")],
        )
        with self.assertRaises(FlowError) as raised:
            prepare(flow, STAGE, level=1, memory={}, config=None)
        self.assertEqual(str(raised.exception), "trial: reward_ms needs a number")

    def test_an_input_of_the_wrong_kind_is_an_error(self) -> None:
        flow = made(
            [
                {"id": "word", "kind": "constant", "value": "left"},
                {"id": "compare", "kind": "compare", "op": ">=", "value": 2},
                {"id": "when", "kind": "when", "action": "level_up"},
            ],
            [
                ("word", "value", "compare", "value"),
                ("compare", "result", "when", "condition"),
                ("when", "action", "move", "action"),
            ],
        )
        with self.assertRaises(FlowError) as raised:
            decide(
                flow,
                STAGE,
                level=1,
                memory={},
                config=None,
                ended=after("correct"),
                prepared={},
            )
        self.assertEqual(
            str(raised.exception), 'compare: input "value" is not a number'
        )

    def test_the_configuration_of_a_level_and_none_past_the_last(self) -> None:
        flow = made(
            [
                {"id": "level", "kind": "level"},
                {"id": "config", "kind": "config"},
            ],
            [
                ("level", "value", "config", "level"),
                ("config", "reward_ms", "trial", "reward_ms"),
                ("config", "choice_ms", "trial", "choice_ms"),
            ],
        )
        config = StageConfig(
            fields={"reward_ms": 120}, levels=[{"choice_ms": 4000}, {"choice_ms": 2000}]
        )
        values = prepare(flow, STAGE, level=2, memory={}, config=config).values
        self.assertEqual((values["reward_ms"], values["choice_ms"]), (120, 2000))
        with self.assertRaises(FlowError) as raised:
            prepare(flow, STAGE, level=3, memory={}, config=config)
        self.assertEqual(
            str(raised.exception), "config: the configuration has no level 3"
        )
        with self.assertRaises(FlowError) as raised:
            prepare(flow, STAGE, level=1, memory={}, config=None)
        self.assertEqual(
            str(raised.exception), "config: the stage has no configuration file"
        )

    def test_garbled_memory_is_an_error(self) -> None:
        flow = made(
            [
                {"id": "tally", "kind": "tally", "window": 3},
                {"id": "compare", "kind": "compare", "op": ">=", "value": 1},
                {"id": "when", "kind": "when", "action": "level_up"},
            ],
            [
                ("trial", "correct", "tally", "hit"),
                ("tally", "rate", "compare", "value"),
                ("compare", "result", "when", "condition"),
                ("when", "action", "move", "action"),
            ],
        )
        with self.assertRaises(FlowError) as raised:
            decide(
                flow,
                STAGE,
                level=1,
                memory={"tally": {"level": 1}},
                config=None,
                ended=after("correct"),
                prepared={},
            )
        self.assertEqual(raised.exception.node, "tally")

    def test_an_empty_flow_gives_the_defaults_and_no_move(self) -> None:
        empty = made([], [])
        prepared = prepare(empty, STAGE, level=1, memory={}, config=None)
        self.assertEqual(prepared.values, default_values(STAGE.machine))
        decided = decide(
            empty,
            STAGE,
            level=1,
            memory={},
            config=None,
            ended=after("correct"),
            prepared={},
        )
        self.assertEqual(decided.action, FlowAction.none)

    def test_a_flow_needs_one_trial_and_one_move(self) -> None:
        flow = StageFlow.model_validate({"nodes": [], "edges": [], "layout": {}})
        with self.assertRaises(FlowError) as raised:
            prepare(flow, STAGE, level=1, memory={}, config=None)
        self.assertEqual(str(raised.exception), 'trial: needs exactly one "trial" node')

    def test_the_outcome_is_that_of_the_last_state_with_one(self) -> None:
        self.assertEqual(
            ended(STAGE, ["cue", "reward", "iti"]),
            Ended(outcome="correct", state="reward"),
        )
        self.assertIsNone(ended(STAGE, ["cue"]))


class TwoAcTests(unittest.TestCase):
    """The five stages of 2ac-vocalization-discriminate, with flows drawn from its Python."""

    def test_every_level_gives_values_the_machine_takes(self) -> None:
        for raw in TWO_AC["stages"]:
            stage = Stage.model_validate(raw)
            flow = StageFlow.model_validate(TWO_AC["flows"][stage.name])
            config = StageConfig.model_validate(TWO_AC["configs"][stage.name])
            # As cogforge's levelsOf: the longest table, a settlement's, the configuration's.
            levels = max(
                1,
                *(len(node.rows) for node in flow.nodes if isinstance(node, TableNode)),
                *(
                    node.levels
                    for node in flow.nodes
                    if isinstance(node, RateSettleNode)
                ),
                len(config.levels),
            )
            for level in range(1, levels + 1):
                for draw in (0, 0.5, 0.99):
                    with self.subTest(stage=stage.name, level=level, draw=draw):
                        # A value the machine cannot take would raise.
                        prepare(
                            flow,
                            stage,
                            level=level,
                            memory={},
                            config=config,
                            functions=FUNCTIONS,
                            draw=dice(draw),
                        )

    def test_the_tone_train_is_cut_to_whole_tones_by_the_example_function(
        self,
    ) -> None:
        name = "visual_two_choice_training"
        stage = Stage.model_validate(
            next(raw for raw in TWO_AC["stages"] if raw["name"] == name)
        )
        flow = StageFlow.model_validate(TWO_AC["flows"][name])
        config = StageConfig.model_validate(TWO_AC["configs"][name])
        prepared = prepare(
            flow,
            stage,
            level=1,
            memory={},
            config=config,
            functions=FUNCTIONS,
            draw=dice(0.37),
        )
        drawn = prepared.trace["tone_drawn"]["value"]
        unit = config.fields["pure_tone_unit_duration_ms"]
        interval = config.fields["pure_tone_interval_ms"]
        assert isinstance(drawn, int) and isinstance(unit, float | int)
        assert isinstance(interval, float | int)
        expected = whole_tone_units(drawn_ms=drawn, unit_ms=unit, interval_ms=interval)
        self.assertEqual(prepared.values["tone_ms"], expected)
        self.assertNotEqual(drawn, expected)

    def test_a_settlement_counts_only_the_trials_where_the_screen_was_touched(
        self,
    ) -> None:
        name = "visual_category_position_decoupling_training"
        stage = Stage.model_validate(
            next(raw for raw in TWO_AC["stages"] if raw["name"] == name)
        )
        flow = StageFlow.model_validate(TWO_AC["flows"][name])
        config = StageConfig.model_validate(TWO_AC["configs"][name])
        memory: Memory = {}
        actions: list[FlowAction] = []
        # 19 correct and 1 late: 20 trials, all touched ones correct.
        trials = [Ended(outcome="correct", state="correct")] * 19 + [
            Ended(outcome="miss", state="late")
        ]
        for trial in trials:
            decided = decide(
                flow,
                stage,
                level=1,
                memory=memory,
                config=config,
                ended=trial,
                prepared={},
                draw=dice(0),
            )
            memory = decided.memory
            actions.append(decided.action)
        self.assertEqual(actions[-1], FlowAction.level_up)
        self.assertTrue(all(action == FlowAction.none for action in actions[:-1]))


if __name__ == "__main__":
    unittest.main()
