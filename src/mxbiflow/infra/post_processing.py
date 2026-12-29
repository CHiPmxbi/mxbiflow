from collections.abc import Sequence
from datetime import datetime

from pydantic import BaseModel

from ..models.animal import AnimalSessionState
from ..models.session import Session
from ..models.trial import TrialMark


class StageSummary(BaseModel):
    name: str
    trials: int
    # None in a stage without levels.
    initial_level: int | None
    final_level: int | None


class AnimalSummary(BaseModel):
    name: str
    trials: int
    accuracy: float | None
    """Correct among the trials that count, as the trial status reports it."""
    duration_seconds: float
    stages: list[StageSummary]


class SessionSummary(BaseModel):
    """What a run did, per animal."""

    experiment: str
    session_id: int
    started_at: datetime | None
    ended_at: datetime | None
    duration_seconds: float
    animals: list[AnimalSummary]


def accuracy(trials: Sequence[TrialMark], animal: str | None = None) -> float | None:
    """Correct among the judged trials (of ``animal``); None without judged trials.

    Trials are judged by the ``correct`` the stage passes to ``publish_trial``, so
    accuracy needs no stage-specific data.
    """
    judged = [
        t.correct
        for t in trials
        if t.correct is not None and (animal is None or t.animal == animal)
    ]
    return sum(judged) / len(judged) if judged else None


def _calc_animal_duration(sessions: Sequence[AnimalSessionState]) -> float:
    total = 0.0
    for s in sessions:
        if s.start_at and s.end_at:
            total += (s.end_at - s.start_at).total_seconds()
    return total


def summarize(session: Session, trials: Sequence[TrialMark]) -> SessionSummary:
    animal_summaries: list[AnimalSummary] = []

    for name, animal in session.animals.items():
        stages: list[StageSummary] = []
        for stage_name, stage_state in animal.stages.items():
            initial, final = stage_state.initial_progress, stage_state.progress
            stages.append(
                StageSummary(
                    name=stage_name,
                    trials=stage_state.stage_trial_id,
                    initial_level=None if initial is None else initial.level,
                    final_level=None if final is None else final.level,
                )
            )

        animal_summaries.append(
            AnimalSummary(
                name=name,
                trials=animal.trial_id,
                accuracy=accuracy(trials, name),
                duration_seconds=_calc_animal_duration(animal.animal_sessions),
                stages=stages,
            )
        )

    duration = 0.0
    if session.start_at and session.end_at:
        duration = (session.end_at - session.start_at).total_seconds()

    return SessionSummary(
        experiment=session.experiment,
        session_id=session.session_id,
        started_at=session.start_at,
        ended_at=session.end_at,
        duration_seconds=duration,
        animals=animal_summaries,
    )
