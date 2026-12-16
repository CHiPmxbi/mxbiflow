import json
from collections.abc import Mapping
from pathlib import Path

from ..models.session import Session

type LogRecord = Mapping[str, object]


class DataLogger:
    """Appends records to ``<name>.jsonl`` in the stage's data directory."""

    def __init__(self, session: Session, *, animal: str, stage: str, name: str) -> None:
        self._path = session.absolute_animal_data_path(animal) / stage / f"{name}.jsonl"

    @property
    def path(self) -> Path:
        return self._path

    def save(self, record: LogRecord) -> None:
        """Append ``record`` as one line; raises when it cannot be written."""
        line = json.dumps(record, ensure_ascii=False)
        self._path.parent.mkdir(parents=True, exist_ok=True)
        with self._path.open("a", encoding="utf-8") as f:
            f.write(line + "\n")
