"""mxbiflow's own remote commands: the operator's actions available for explicit registration.

See ``docs/en/remote-control.md``.
"""

from collections.abc import Callable, Sequence
from typing import Any, Literal

from pydantic import BaseModel, Field, create_model

from ..commands import NoParams, RemoteCommand, Reply
from .controls import Controls


class RewardParams(BaseModel):
    duration_ms: int = Field(gt=0, le=10_000, title="Duration (ms)")


def builtin_commands(
    controls: Controls, stages: Sequence[str]
) -> list[RemoteCommand[Any]]:
    """mxbiflow's own commands; ``switch_stage`` offers the registered ``stages``."""
    commands: list[RemoteCommand[Any]] = [
        _without_params("level_up", "Level up", controls.level_up),
        _without_params("level_down", "Level down", controls.level_down),
        _without_params("next_stage", "Next stage", controls.next_stage),
        _without_params("prev_stage", "Previous stage", controls.prev_stage),
    ]
    if stages:
        commands.append(_switch_stage(controls, stages))
    commands += [
        RemoteCommand(
            name="reward",
            title="Give reward",
            description="Manual reward on rewarder 0.",
            handler=lambda params: controls.reward(params.duration_ms),
            params=RewardParams,
        ),
        _without_params("screenshot", "Screenshot", controls.screenshot),
        RemoteCommand(
            name="quit",
            title="Quit",
            description="End the run, as Esc does.",
            handler=lambda _params: controls.quit(),
            params=NoParams,
            confirm=True,
            stop=True,
        ),
    ]
    return commands


def _without_params(
    name: str, title: str, action: Callable[[], Reply]
) -> RemoteCommand[NoParams]:
    return RemoteCommand(
        name=name, title=title, handler=lambda _params: action(), params=NoParams
    )


def _switch_stage(controls: Controls, stages: Sequence[str]) -> RemoteCommand[Any]:
    params = create_model(
        "SwitchStageParams",
        stage=(Literal[tuple(stages)], Field(title="Stage")),  # pyright: ignore[reportInvalidTypeForm, reportArgumentType]
    )
    return RemoteCommand(
        name="switch_stage",
        title="Switch stage",
        description="Move the current animal to a registered stage.",
        handler=lambda params: controls.switch_stage(params.stage),  # pyright: ignore[reportAttributeAccessIssue]
        params=params,
    )
