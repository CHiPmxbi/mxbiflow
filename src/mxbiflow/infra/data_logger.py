import json
from collections.abc import Mapping
from dataclasses import dataclass
from pathlib import Path

from ..models.session import Session

type LogRecord = Mapping[str, object]


@dataclass(frozen=True, kw_only=True)
class DataFile:
    """A file an experiment writes in a stage's data directory, one per animal and stage.

    Stages write it, usually with :class:`DataLogger`. The experiment's ``main``
    hands the same object to whatever takes the data further, so neither repeats
    its name.
    """

    name: str
    """The whole file name, such as ``result.jsonl``."""


RESULT = DataFile(name="result.jsonl")
"""The trial records of a stage."""


class DataLogger:
    """Appends records to ``file``, a JSON Lines file in the stage's data directory."""

    def __init__(
        self, session: Session, *, animal: str, stage: str, file: DataFile
    ) -> None:
        if not file.name.endswith(".jsonl"):
            raise ValueError(
                f"{file.name}: DataLogger writes JSON Lines, name it .jsonl"
            )
        self._path = session.absolute_animal_data_path(animal) / stage / file.name

    @property
    def path(self) -> Path:
        return self._path

    def save(self, record: LogRecord) -> None:
        """Append ``record`` as one line; raises when it cannot be written."""
        line = json.dumps(record, ensure_ascii=False)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
