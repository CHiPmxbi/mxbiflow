"""A stage's flow: what goes on between its trials, drawn as a graph of nodes around them.

Flows are drawn in cogforge's stage-flow prototype (cagelab/cogforge#39), which keeps them
beside the experiment, and are evaluated here: cogforge's editor asks ``mxbiflow editor``.
The graph is a stage's (:class:`~mxbiflow.statemachine.stage.Stage`): what leads into the
Trial node gives the next trial's values (``prepare``, as ``next_trial()``), and what
leads from it to the Move node says whether the animal moves after the trial
(``decide``, as ``decide(record)``).

Function nodes are functions of the experiment's own Python modules, which MXBIFlow
calls (:mod:`.functions`); mxbiflow's own example module is :mod:`.examples`.

`models.py` is generated from `flow.schema.json`, which is copied from cogforge
(`schema/flow.schema.json`). Never edit it by hand: copy the new schema over and run
`uv run datamodel-codegen --input src/mxbiflow/flow/flow.schema.json --output
src/mxbiflow/flow/models.py`.
"""

from .evaluate import (
    Decided,
    Ended,
    FlowError,
    Memory,
    Prepared,
    StageConfig,
    Trace,
    decide,
    ended,
    prepare,
)
from .functions import FlowFunction, Functions, Problem, load_functions
from .models import FlowAction, StageFlow

__all__ = [
    "Decided",
    "Ended",
    "FlowAction",
    "FlowError",
    "FlowFunction",
    "Functions",
    "Memory",
    "Prepared",
    "Problem",
    "StageConfig",
    "StageFlow",
    "Trace",
    "decide",
    "ended",
    "load_functions",
    "prepare",
]
