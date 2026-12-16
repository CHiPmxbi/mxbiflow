"""The configuration of one run, complete enough to run the experiment once (#350).

It says nothing of where it came from or where the data goes. Whoever starts a
run from elsewhere adds that around it
(:class:`mxbiflow.cogsoma.dto.remote.RemoteConfiguration`).
"""

from collections.abc import Iterable
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict

from ..driver import MXBIModel
from ..errors import reasons
from ..models.session import SessionConfig
from ..models.subject import Subject
from .config_store import InvalidConfigError


class Configuration(BaseModel):
    model_config = ConfigDict(frozen=True)

    session: SessionConfig
    hardware: MXBIModel

    @classmethod
    def read(cls, path: Path) -> Self:
        """Return the configuration in the file ``path``; unknown fields are refused.

        Raises :class:`~mxbiflow.core.config_store.InvalidConfigError`.
        """
        try:
            return cls.model_validate_json(path.read_bytes(), extra="forbid")
        except OSError as error:
            raise InvalidConfigError(
                f"cannot read the configuration {path}: {error.strerror}"
            ) from error
        except ValueError as error:
            raise InvalidConfigError(
                f"the configuration {path} is invalid: {'; '.join(reasons(error))}"
            ) from error

    def with_subjects(self, subjects: Iterable[Subject]) -> Self:
        """This configuration with ``subjects`` as they are after a run."""
        session = self.session.model_copy(update={"subjects": tuple(subjects)})
        return self.model_copy(update={"session": session})

    def write(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.model_dump_json(indent=2), encoding="utf-8")
