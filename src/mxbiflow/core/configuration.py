"""The configuration of one run, complete enough to run the experiment once."""

from collections.abc import Iterable
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict

from ..driver import MXBIModel
from ..models.session_config import SessionConfig
from ..models.subject import Subject
from .config_store import read_json_file, replace_file, validate_config
from .hardware import read_hardware


class Configuration(BaseModel):
    model_config = ConfigDict(frozen=True)

    session: SessionConfig
    hardware: MXBIModel

    @classmethod
    def read(cls, path: Path) -> Self:
        """Return the configuration in the file ``path``; unknown fields are refused.

        Raises ``InvalidConfigError``.
        """
        session = validate_config(SessionConfig, read_json_file(path), path)
        return cls(session=session, hardware=read_hardware()[0])

    def with_subjects(self, subjects: Iterable[Subject]) -> Self:
        """This configuration with ``subjects`` as they are after a run."""
        session = self.session.model_copy(update={"subjects": tuple(subjects)})
        return self.model_copy(update={"session": session})

    def write(self, path: Path) -> None:
        replace_file(path, self.session.model_dump_json(indent=2).encode())
