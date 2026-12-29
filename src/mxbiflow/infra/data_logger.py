import json
from collections.abc import Mapping
from pathlib import Path

from ..models.session import Session

type LogRecord = Mapping[str, object]


class DataLogger:
    """Appends records to ``result.jsonl`` in the stage's data directory."""

    def __init__(self, session: Session, *, animal: str, stage: str) -> None:
        if Path(stage).name != stage or stage in {"", ".", ".."}:
            raise ValueError("invalid stage directory")
        self._stage = session.visit_path(animal) / stage
        self._number = session.state.animals[animal].trial_id

    @property
    def path(self) -> Path:
        path = self._stage / str(self._number)
        path.mkdir(parents=True, exist_ok=True)
        return path

    def save(self, record: LogRecord) -> None:
        """Append ``record`` as one line; raises when it cannot be written."""
        line = json.dumps(record, ensure_ascii=False)
        self._stage.mkdir(parents=True, exist_ok=True)
        with (self._stage / "result.jsonl").open("a", encoding="utf-8") as f:
            f.write(line + "\n")
