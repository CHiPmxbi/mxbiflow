"""The conformance cases: what the runner gives for fixed trials, for every other
implementation of the format to check against.

``tests/fixtures/conformance/cases.json`` holds them. A ``trial`` case runs stage
``stage`` of ``experiment`` with the fixed ``values``, inputs at ``initial`` levels, then
applies ``steps`` in order (an input change, or a touch at screen pixels) at their times
in ms, and lets time run to ``end``. ``expected`` is what the runner gave: the states
``visited`` with entry times, the final ``state`` (``None`` once the trial ended), what is
``shown``, the ``outcome``, every change of an output in ``edges`` and the ``error`` that
ended the trial. When the format's meaning changes on purpose, write the cases again with
``uv run python -m mxbiflow.statemachine.conformance <cases.json>``.
"""

import json
import sys
from dataclasses import asdict
from pathlib import Path
from typing import Any

from .host import outcome_of
from .models import Experiment
from .runner import Trial


def run_case(case: dict[str, Any]) -> dict[str, Any]:
    """What the runner gives for a case, in the form of its ``expected``."""
    stage = Experiment.model_validate(case["experiment"]).stages[case["stage"]]
    trial = Trial(stage.machine, case["initial"], 0, dict(case["values"]))
    for step in case["steps"]:
        if "touch" in step:
            x, y = step["touch"]
            trial.touch(x, y, step["t"])
        else:
            trial.set_input(step["input"], step["high"], step["t"])
    trial.advance(case["end"])
    return {
        "visited": [asdict(visit) for visit in trial.visited],
        "state": trial.state,
        "shown": trial.shown,
        "outcome": outcome_of(stage, trial),
        "edges": [asdict(edge) for edge in trial.changes],
        "error": trial.error,
    }


def _whole(value: Any) -> Any:
    """``value`` with whole floats as integers, as JSON written elsewhere has them."""
    if isinstance(value, float) and value.is_integer():
        return int(value)
    if isinstance(value, list):
        return [_whole(item) for item in value]
    if isinstance(value, dict):
        return {key: _whole(item) for key, item in value.items()}
    return value


def write(path: Path) -> None:
    """Write every case's ``expected`` again with what the runner now gives."""
    cases: list[dict[str, Any]] = json.loads(path.read_text(encoding="utf-8"))
    for case in cases:
        case["expected"] = _whole(run_case(case))
    text = json.dumps(cases, indent=2, ensure_ascii=False)
    path.write_text(text + "\n", encoding="utf-8")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        raise SystemExit(
            "usage: python -m mxbiflow.statemachine.conformance <cases.json>"
        )
    write(Path(sys.argv[1]))
