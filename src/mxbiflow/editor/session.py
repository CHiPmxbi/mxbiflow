"""One editor's simulated trial, run by the runner as a rig would run it, and the
evaluation of its stages' flows."""

from pathlib import Path

from .. import flow
from ..statemachine.host import outcome_of
from ..statemachine.models import Stage
from ..statemachine.runner import Trial
from .protocol import (
    Advance,
    Decide,
    DecidedView,
    FunctionsView,
    LoadFunctions,
    Prepare,
    PreparedView,
    Request,
    SetInput,
    Start,
    Stop,
    Touch,
    TrialView,
)


class RequestError(Exception):
    """A request that cannot be done; its message is the reply."""


class Session:
    """The trial an editor runs, one at a time, and the functions its flows call: those
    of the project at ``project`` or above it, loaded when first needed and again when
    asked."""

    def __init__(self, *, project: Path) -> None:
        self._project = project
        self._functions: flow.Functions | None = None
        self._stage: Stage | None = None
        self._trial: Trial | None = None

    def handle(
        self, request: Request
    ) -> TrialView | PreparedView | DecidedView | FunctionsView:
        try:
            match request:
                case LoadFunctions():
                    self._functions = flow.load_functions(start=self._project)
                    return FunctionsView.of(self._functions)
                case Prepare():
                    return _prepare(request, self._loaded())
                case Decide():
                    return _decide(request, self._loaded())
                case _:
                    return self._run(request)
        except flow.FlowError as error:
            raise RequestError(str(error)) from error

    def _loaded(self) -> flow.Functions:
        if self._functions is None:
            self._functions = flow.load_functions(start=self._project)
        return self._functions

    def _run(self, request: Start | Advance | SetInput | Touch | Stop) -> TrialView:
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


def _prepare(request: Prepare, functions: flow.Functions) -> PreparedView:
    prepared = flow.prepare(
        request.flow,
        request.stage,
        level=request.level,
        memory=request.memory,
        config=request.config,
        functions=functions,
    )
    return PreparedView(values=prepared.values, trace=prepared.trace)


def _decide(request: Decide, functions: flow.Functions) -> DecidedView:
    ended = flow.ended(request.stage, [visit.state for visit in request.visited])
    if ended is None:
        raise RequestError(
            "the trial ended without an outcome: the flow decides nothing"
        )
    decided = flow.decide(
        request.flow,
        request.stage,
        level=request.level,
        memory=request.memory,
        config=request.config,
        ended=ended,
        prepared=request.prepared,
        functions=functions,
    )
    return DecidedView(
        action=decided.action, memory=decided.memory, trace=decided.trace
    )
