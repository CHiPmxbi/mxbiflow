from collections.abc import Sequence
from datetime import datetime

from pydantic import BaseModel

from ..models.animal import AnimalSessionState
from ..models.session import Session
from ..models.trial import TrialMark


class StageSummary(BaseModel):
    name: str
    trials: int
    initial_level: int
    final_level: int


class AnimalSummary(BaseModel):
    name: str
    total_trials: int
    total_duration_seconds: float
    stages: list[StageSummary]


class SessionSummary(BaseModel):
    session_id: int
    start_at: datetime | None
    end_at: datetime | None
    duration_seconds: float
    experimenter: str = ""
    reward_type: str
    total_animals: int
    note: str = ""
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


def summarize(session: Session) -> SessionSummary:
    animal_summaries: list[AnimalSummary] = []

    for name, animal in session.animals.items():
        stages: list[StageSummary] = []
        for stage_name, stage_state in animal.stages.items():
            stages.append(
                StageSummary(
                    name=stage_name,
                    trials=stage_state.stage_trial_id,
                    initial_level=stage_state.initial_level,
                    final_level=stage_state.level,
                )
            )

        animal_summaries.append(
            AnimalSummary(
                name=name,
                total_trials=animal.trial_id,
                total_duration_seconds=_calc_animal_duration(animal.animal_sessions),
                stages=stages,
            )
        )

    duration = 0.0
    if session.start_at and session.end_at:
        duration = (session.end_at - session.start_at).total_seconds()

    return SessionSummary(
        session_id=session.session_id,
        start_at=session.start_at,
        end_at=session.end_at,
        duration_seconds=duration,
        experimenter=session.experimenter,
        reward_type=session.reward_type.value,
        total_animals=len(session.animals),
        note=session.note,
        animals=animal_summaries,
    )


class AnimalRun(BaseModel):
    name: str
    trials: int
    accuracy: float | None
    """Correct among the trials that count, as the trial status reports it."""
    duration_seconds: float
    stages: list[StageSummary]


class RunSummary(BaseModel):
    """What a run did, per animal."""

    session_id: int
    started_at: datetime | None
    ended_at: datetime | None
    duration_seconds: float
    animals: list[AnimalRun]


def run_summary(session: Session, trials: Sequence[TrialMark]) -> RunSummary:
    summary = summarize(session)
    return RunSummary(
        session_id=summary.session_id,
        started_at=summary.start_at,
        ended_at=summary.end_at,
        duration_seconds=summary.duration_seconds,
        animals=[
            AnimalRun(
                name=animal.name,
                trials=animal.total_trials,
                accuracy=accuracy(trials, animal.name),
                duration_seconds=animal.total_duration_seconds,
                stages=animal.stages,
            )
            for animal in summary.animals
        ],
    )
