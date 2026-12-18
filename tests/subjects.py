"""Subjects for tests."""

from typing import Any
from uuid import UUID

from mxbiflow.models.levels import Levels
from mxbiflow.models.subject import Subject, SubjectConfig


def make_subject(
    name: str,
    rfid_tag: str,
    *,
    stage: str = "idle",
    level: int | None = None,
    stages: dict[str, dict[str, Any]] | None = None,
    id: UUID | None = None,
) -> Subject:
    return Subject(
        id=id,
        name=name,
        rfid_tag=rfid_tag,
        config=SubjectConfig(
            stage=stage,
            progress=None if level is None else Levels(level=level),
            stages=stages or {},
        ),
    )
