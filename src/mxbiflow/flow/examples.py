"""Functions for the function nodes of cogforge's 2AC example (its
``src/model/flow-example-2ac.ts``). mxbiflow's own ``pyproject.toml`` names this module
for its flows, so ``mxbiflow editor`` run in mxbiflow's repository can call them."""


def whole_tone_units(drawn_ms: float, unit_ms: float, interval_ms: float) -> float:
    """A tone train's length cut to whole tones: the tone-and-gap cycles that fit in
    ``drawn_ms``, and one more tone if it fits whole."""
    cycles, rest = divmod(drawn_ms, unit_ms + interval_ms)
    return cycles * (unit_ms + interval_ms) + (unit_ms if rest >= unit_ms else 0)
