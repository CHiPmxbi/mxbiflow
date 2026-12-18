from dataclasses import dataclass
from datetime import UTC, datetime
from pathlib import Path

from pydantic import BaseModel, Field

from ..errors import RunRefused, reasons
from ..utils.atomic_write import atomic_write


class SessionRuntimeState(BaseModel):
    day: str = Field(default_factory=lambda: datetime.now(UTC).date().isoformat())
    last_session_id: int = Field(default=0, ge=0)


class RuntimeState(BaseModel):
    session: SessionRuntimeState = Field(default_factory=SessionRuntimeState)


@dataclass(frozen=True)
class SessionCounter:
    """Numbers the sessions of a day, kept in the file ``path``."""

    path: Path

    def next(self) -> int:
        """Take the day's next number.

        Raises :class:`~mxbiflow.errors.RunRefused` for a file it cannot read.
        """
        state = self._load()
        today = datetime.now(UTC).date().isoformat()
        if state.session.day != today:
            state.session = SessionRuntimeState(day=today)
        state.session.last_session_id += 1
        atomic_write(self.path, state.model_dump_json())
        return state.session.last_session_id

    def _load(self) -> RuntimeState:
        if not self.path.exists():
            return RuntimeState()

        try:
            return RuntimeState.model_validate_json(self.path.read_text())
        except (OSError, ValueError) as error:
            raise RunRefused(
                f"cannot read the session counter {self.path}, repair or delete it: "
                f"{'; '.join(reasons(error))}"
            ) from error
