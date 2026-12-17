"""How far a list of steps is."""

from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, replace
from typing import Literal

from ..utils.logger import logger


@dataclass(frozen=True)
class Step:
    """Something to do; ``name`` is stable, ``label`` is the text to show."""

    name: str
    label: str


@dataclass(frozen=True)
class StepProgress:
    step: Step
    state: Literal["waiting", "running", "done", "failed"] = "waiting"
    done: float = 0
    total: float | None = None
    in_bytes: bool = False
    """``done`` and ``total`` are bytes rather than a count."""
    url: str | None = None
    """Where to see the result."""
    reason: str | None = None
    """Why the step failed."""


class Progress:
    """The steps in order, each with its state.

    Whoever shows them is told of every change (:meth:`on_change`) and reads
    :attr:`steps`. Only the main thread may change them, because the rig's screen can
    only be drawn from there.
    """

    def __init__(self) -> None:
        self._steps: list[StepProgress] = []
        self._listeners: list[Callable[[], None]] = []

    @property
    def steps(self) -> tuple[StepProgress, ...]:
        return tuple(self._steps)

    def on_change(self, listener: Callable[[], None]) -> None:
        """Call ``listener`` after every change. The step waits for it, and an
        error it raises would fail the step."""
        self._listeners.append(listener)

    @contextmanager
    def step(self, *steps: Step) -> Iterator[None]:
        """Show ``steps`` while the ``with`` block does them.

        The first is running from the start. The block may mark them itself; the ones
        it leaves open are done when it ends. When it raises, they are failed and the
        program goes on after the block.
        """
        self.add(steps)
        self.start(steps[0])
        try:
            yield
        except Exception as error:  # noqa: BLE001 - shown as a failed step
            logger.exception("failed: %s", ", ".join(step.label for step in steps))
            self.fail(steps, str(error) or type(error).__name__)
        else:
            for now in self.steps:
                if now.step in steps and now.state in ("waiting", "running"):
                    self.done(now.step)

    def add(self, steps: Iterable[Step]) -> None:
        """Append ``steps``, waiting."""
        self._steps.extend(StepProgress(step) for step in steps)
        self._changed()

    def start(
        self, step: Step, *, total: float | None = None, in_bytes: bool = False
    ) -> None:
        """Mark ``step`` running; one that was not added before is appended."""
        self._set(StepProgress(step, state="running", total=total, in_bytes=in_bytes))

    def advance(self, step: Step, done: float) -> None:
        self._set(replace(self._started(step), done=done))

    def done(self, step: Step, *, url: str | None = None) -> None:
        self._set(replace(self._started(step), state="done", url=url))

    def fail(self, steps: Iterable[Step], reason: str) -> None:
        """Mark those of ``steps`` that are listed and not done as failed."""
        wanted = set(steps)
        self._steps = [
            replace(now, state="failed", reason=reason)
            if now.step in wanted and now.state != "done"
            else now
            for now in self._steps
        ]
        self._changed()

    def _find(self, step: Step) -> int | None:
        return next((i for i, now in enumerate(self._steps) if now.step == step), None)

    def _started(self, step: Step) -> StepProgress:
        index = self._find(step)
        if index is None:
            raise ValueError(f"step {step.name} was not started")
        return self._steps[index]

    def _set(self, progress: StepProgress) -> None:
        """Replace the entry of ``progress.step``, or append it when there is none."""
        index = self._find(progress.step)
        if index is None:
            self._steps.append(progress)
        else:
            self._steps[index] = progress
        self._changed()

    def _changed(self) -> None:
        for listener in self._listeners:
            listener()
