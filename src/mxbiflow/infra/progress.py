"""How far a list of steps is. It does not know who shows it."""

from collections.abc import Callable, Iterable
from dataclasses import dataclass, replace
from threading import Lock
from typing import Literal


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
    retry: bool = False
    """The failed step is retried at the next start."""


class Progress:
    """The steps in order, each with its state.

    The thread that runs the steps updates them; :attr:`steps` may be read from any.
    """

    def __init__(self) -> None:
        self._lock = Lock()
        self._steps: list[StepProgress] = []
        self._listeners: list[Callable[[], None]] = []

    @property
    def steps(self) -> tuple[StepProgress, ...]:
        with self._lock:
            return tuple(self._steps)

    def on_change(self, listener: Callable[[], None]) -> None:
        """Call ``listener`` after every change, on the thread that made it."""
        self._listeners.append(listener)

    def add(self, steps: Iterable[Step]) -> None:
        """Append ``steps``, waiting."""
        with self._lock:
            self._steps.extend(StepProgress(step) for step in steps)
        self._changed()

    def start(
        self, step: Step, *, total: float | None = None, in_bytes: bool = False
    ) -> None:
        """Mark ``step`` running; one that was not added before is appended."""
        started = StepProgress(step, state="running", total=total, in_bytes=in_bytes)
        with self._lock:
            if (index := self._find(step)) is None:
                self._steps.append(started)
            else:
                self._steps[index] = started
        self._changed()

    def advance(self, step: Step, done: float) -> None:
        self._update(step, lambda now: replace(now, done=done))

    def done(self, step: Step, *, url: str | None = None) -> None:
        self._update(step, lambda now: replace(now, state="done", url=url))

    def fail(self, steps: Iterable[Step], reason: str, *, retry: bool) -> None:
        """Mark those of ``steps`` that are listed and not done as failed."""
        wanted = set(steps)
        with self._lock:
            self._steps = [
                replace(now, state="failed", reason=reason, retry=retry)
                if now.step in wanted and now.state != "done"
                else now
                for now in self._steps
            ]
        self._changed()

    def _find(self, step: Step) -> int | None:
        return next((i for i, now in enumerate(self._steps) if now.step == step), None)

    def _update(
        self, step: Step, change: Callable[[StepProgress], StepProgress]
    ) -> None:
        with self._lock:
            index = self._find(step)
            if index is None:
                raise ValueError(f"step {step.name} was not started")
            self._steps[index] = change(self._steps[index])
        self._changed()

    def _changed(self) -> None:
        for listener in self._listeners:
            listener()
