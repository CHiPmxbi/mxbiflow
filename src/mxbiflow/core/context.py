from collections.abc import Mapping, Sequence
from datetime import UTC, datetime
from pathlib import Path
from typing import Protocol

from pydantic import BaseModel

from mxbiflow.driver import MXBI
from mxbiflow.driver.eyetracker.eyetracker import EyeSample

from ..infra.timer import FrameTimer
from ..models.session import Session
from ..models.trial import TrialMark, split_record
from .path import get_data_dir_path


class TrialPublisher(Protocol):
    """Takes each finished trial, to report it outside the rig."""

    def publish(
        self,
        record: BaseModel | Mapping[str, object],
        *,
        correct: bool | None,
        trials: Sequence[TrialMark],
    ) -> None:
        """``trials`` are the run's trials so far, this one last."""
        ...

    def close(self) -> None: ...


class MXBIFlow:
    def __init__(self, session: Session, mxbi: MXBI) -> None:
        self._session = session
        self._timer = FrameTimer()
        self._mxbi = mxbi
        self._trial_publisher: TrialPublisher | None = None
        self._trials: list[TrialMark] = []

    @property
    def session(self) -> Session:
        return self._session

    @property
    def timer(self) -> FrameTimer:
        return self._timer

    @property
    def mxbi(self) -> MXBI:
        return self._mxbi

    @property
    def eye_sample(self) -> EyeSample | None:
        """Return the eye-tracking sample available for this frame.

        ``None`` when no eyetracker is configured, or when no usable sample is
        available: none measured yet, aged out, or the sample stream stopped.

        Scenes read this from ``update(dt_s)``, so gaze is consumed once per
        frame without blocking the game loop. See ``docs/eyetracking.md``.
        """
        eyetracker = self._mxbi.eyetracker
        return None if eyetracker is None else eyetracker.sample()

    @property
    def trials(self) -> Sequence[TrialMark]:
        """The trials published so far, of every animal."""
        return self._trials

    @property
    def data_dir(self) -> Path:
        return get_data_dir_path()

    def set_trial_publisher(self, publisher: TrialPublisher) -> None:
        """Give every trial to ``publisher`` too; without one, trials stay on the rig."""
        self._trial_publisher = publisher

    def publish_trial(
        self, record: BaseModel | Mapping[str, object], *, correct: bool | None
    ) -> None:
        """Report a finished trial of the current animal.

        Counts it in the run summary and gives it to the trial publisher, if the
        run has one (:meth:`set_trial_publisher`). Call it
        once per trial; ``correct=None`` leaves the trial out of accuracy.
        Pass the record model, not its dump: its ``AnimalBaseInfo`` becomes the
        event's context and its fields the table's schema hint
        (:mod:`mxbiflow.models.trial`). It also gives the subtitle's level and
        trial, so a level-up trial shows the level it started with; without it
        they come from the session.
        """
        animal = self._session.require_current_animal()
        stage = animal.current_stage
        base_info = split_record(record)[0] if isinstance(record, BaseModel) else None
        self._trials.append(
            TrialMark(
                at=datetime.now(UTC),
                animal=animal.name,
                stage=stage.stage_name,
                level=base_info.level if base_info else stage.level,
                trial_id=base_info.trial_id if base_info else animal.trial_id,
                correct=correct,
            )
        )
        if self._trial_publisher is not None:
            self._trial_publisher.publish(record, correct=correct, trials=self._trials)

    def update(self) -> None:
        self._timer.update()

    def close(self) -> None:
        if self._trial_publisher is not None:
            self._trial_publisher.close()
            self._trial_publisher = None


_current_mxbiflow: MXBIFlow | None = None


def get_mxbiflow() -> MXBIFlow:
    if _current_mxbiflow is None:
        raise RuntimeError("MXBIFlow not initialized")
    return _current_mxbiflow


def set_mxbiflow(mxbiflow: MXBIFlow) -> None:
    global _current_mxbiflow
    if _current_mxbiflow is not None:
        raise RuntimeError("MXBIFlow already initialized")
    _current_mxbiflow = mxbiflow
