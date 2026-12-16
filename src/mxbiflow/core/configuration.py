"""The configuration of one run, one file whatever its source (#343).

A run started by hand uses the experiment's ``config/run.json``, which the
panels write; a run from cogmote uses the file cogmoteGO writes. They have the
same format. The ``cogmote`` section tells them apart: only a run from cogmote
has it, and only :mod:`mxbiflow.cogsoma` reads it.
"""

from pathlib import Path

from pydantic import BaseModel, ConfigDict, JsonValue

from ..driver import MXBIModel
from ..errors import reasons
from ..models.session import SessionConfig
from .config_store import InvalidConfigError


class Configuration(BaseModel):
    model_config = ConfigDict(frozen=True)

    session: SessionConfig
    hardware: MXBIModel
    cogmote: dict[str, JsonValue] | None = None

    @classmethod
    def read(cls, path: Path) -> Configuration:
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

    def write(self, path: Path) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(self.model_dump_json(indent=2), encoding="utf-8")
