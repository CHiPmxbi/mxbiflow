"""mxbiflow's own remote commands: the keyboard shortcuts' actions, and a reward.

A run from cogmote serves them, with the experiment's own commands, through
cogmoteGO's command proxy (:mod:`mxbiflow.cogsoma.cogmote.remote_control`). See
``docs/remote-control.md``.
"""

from collections.abc import Callable, Sequence
from typing import Literal, Protocol

from pydantic import BaseModel, Field, create_model

from ..commands import NoParams, RemoteCommand, Reply
from ..driver.rewarder.rewarder import Rewarder


class RemoteScheduler(Protocol):
    """Scheduler actions reachable from remote commands."""

    def level_up(self) -> None: ...

    def level_down(self) -> None: ...

    def next_stage(self) -> None: ...

    def prev_stage(self) -> None: ...

    def switch_stage(self, stage: str) -> None: ...


class RewardParams(BaseModel):
    duration_ms: int = Field(gt=0, le=10_000, title="Duration (ms)")


def builtin_commands(
    *,
    scheduler: RemoteScheduler,
    rewarder: Rewarder,
    on_capture: Callable[[], None],
    on_quit: Callable[[], None],
    stages: Sequence[str],
) -> list[RemoteCommand]:
    """mxbiflow's own commands; ``switch_stage`` offers the registered ``stages``."""

    def simple(
        name: str, title: str, action: Callable[[], None], **kwargs: bool | str
    ) -> RemoteCommand:
        return RemoteCommand(
            name=name,
            title=title,
            handler=lambda _params: action(),
            params=NoParams,
            **kwargs,  # pyright: ignore[reportArgumentType]
        )

    def reward(params: RewardParams) -> Reply:
        rewarder.give_reward(params.duration_ms)
        return Reply(message=f"gave a {params.duration_ms} ms reward")

    commands = [
        simple("level_up", "Level up", scheduler.level_up),
        simple("level_down", "Level down", scheduler.level_down),
        simple("next_stage", "Next stage", scheduler.next_stage),
        simple("prev_stage", "Previous stage", scheduler.prev_stage),
    ]
    if stages:
        switch_params = create_model(
            "SwitchStageParams",
            stage=(Literal[tuple(stages)], Field(title="Stage")),  # pyright: ignore[reportInvalidTypeForm, reportArgumentType]
        )
        commands.append(
            RemoteCommand(
                name="switch_stage",
                title="Switch stage",
                description="Move the current animal to a registered stage.",
                handler=lambda params: scheduler.switch_stage(params.stage),  # pyright: ignore[reportAttributeAccessIssue]
                params=switch_params,
            )
        )
    commands += [
        RemoteCommand(
            name="reward",
            title="Give reward",
            description="Manual reward on rewarder 0.",
            handler=reward,
            params=RewardParams,
        ),
        simple("screenshot", "Screenshot", on_capture),
        simple(
            "quit",
            "Quit",
            on_quit,
            description="End the run, as Esc does.",
            confirm=True,
            stop=True,
        ),
    ]
    return commands
