"""What one editor asks on ``/ws``: its simulated trial, run by the runner as a rig would
run it, and the boards on USB."""

from ..boards import LinkError, scan
from ..statemachine.host import outcome_of
from ..statemachine.models import Stage
from ..statemachine.runner import Trial
from .protocol import (
    Advance,
    Boards,
    Request,
    Scan,
    SetInput,
    Start,
    Stop,
    Touch,
    TrialView,
)


class RequestError(Exception):
    """A request that cannot be done; its message is the reply."""


class Session:
    """The trial an editor runs, one at a time."""

    def __init__(self) -> None:
        self._stage: Stage | None = None
        self._trial: Trial | None = None

    def handle(self, request: Request) -> TrialView | Boards:
        if isinstance(request, Scan):
            try:
                return Boards(found=scan())
            except LinkError as error:
                raise RequestError(str(error)) from error
        if isinstance(request, Start):
            self._stage = request.stage
            self._trial = Trial(
                request.stage.machine, request.inputs, 0, dict(request.values)
            )
            return self._view()
        trial = self._running(request.t)
        match request:
            case Advance():
                trial.advance(request.t)
            case SetInput():
                if request.input not in trial.inputs:
                    raise RequestError(f'the machine has no input "{request.input}"')
                trial.set_input(request.input, request.high, request.t)
            case Touch():
                trial.touch(request.x, request.y, request.t)
            case Stop():
                trial.stop(request.t)
        return self._view()

    def _running(self, t: float) -> Trial:
        if self._trial is None:
            raise RequestError("no trial has started")
        if t < self._trial.now:
            raise RequestError(
                f"time went back: {t} ms is before the trial's {self._trial.now} ms"
            )
        return self._trial

    def _view(self) -> TrialView:
        trial, stage = self._trial, self._stage
        assert trial is not None and stage is not None
        return TrialView(
            state=trial.state,
            error=trial.error,
            outcome=outcome_of(stage, trial),
            values=trial.values,
            visited=trial.visited,
            now=trial.now,
            inputs=trial.inputs,
            outputs=trial.outputs,
            changes=trial.changes,
            levels=trial.levels,
            host=trial.host_marks,
            queue=trial.queue,
            shown=trial.shown,
            sounds=trial.sounds,
            flashing=bool(trial.flashes),
            log=trial.log,
        )
