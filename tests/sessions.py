"""Sessions for tests."""

from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from mxbiflow.models.session import Session
from mxbiflow.models.session_config import SessionConfig
from mxbiflow.models.session_counter import SessionCounter
from mxbiflow.models.stage_config import StageDefinition


@dataclass(frozen=True)
class FixedNumber(SessionCounter):
    """Gives every session the same number, without a file."""

    path: Path = Path("unused.json")
    number: int = 1

    def next(self) -> int:
        return self.number


def session_of(
    config: SessionConfig,
    *,
    stages: Mapping[str, StageDefinition] | None = None,
    number: int = 1,
    data_root: Path = Path("unused"),
) -> Session:
    return Session(
        config,
        stages=stages or {},
        experiment="TestTask",
        counter=FixedNumber(number=number),
        data_root=data_root,
    )
