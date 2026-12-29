"""Where the wizard's panels read and save their configuration.

That is the experiment's own file (``LocalPanelSource``), or the source a
``Rig`` gives once the operator signed in.
"""

from typing import Protocol

from pydantic import ValidationError
from PySide6.QtWidgets import QWidget

from ..core.config_store import (
    ConfigStore,
    InvalidConfigError,
    read_json_file,
    replace_file,
    validate_config,
)
from ..core.hardware import read_hardware, save_hardware
from ..core.path import get_database_path, get_run_config_path
from ..driver import MXBIModel
from ..driver.audioplayer.frequency_response_table import FrequencyResponseTable
from ..models.database import MXBIDatabase
from ..models.session_config import SessionConfig
from .components.animal import AnimalOption


class PanelError(Exception):
    """A panel cannot load or save; the message says why, for the operator.

    ``reloaded`` means the source loaded its configuration again, so the panel
    shows it again before the operator retries.
    """

    def __init__(self, message: str, *, reloaded: bool = False) -> None:
        super().__init__(message)
        self.reloaded = reloaded


class PanelSource(Protocol):
    """The configuration the panels show and save.

    Loading and saving raise ``PanelError``. A save keeps everything
    given or nothing.
    """

    @property
    def animals_origin(self) -> str:
        """Where the animals come from, for messages: ``the animals in ...``."""
        ...

    @property
    def read_only(self) -> str:
        """Why nothing can be saved or run from here; empty when it can."""
        ...

    @property
    def notice(self) -> str:
        """Something the operator should know about the loaded data; may be empty."""
        ...

    def hardware(self) -> MXBIModel: ...

    def save_hardware(self, hardware: MXBIModel) -> None: ...

    def experimenters(self) -> list[str]: ...

    def animals(self) -> tuple[AnimalOption, ...]:
        """The animals that may take part."""
        ...

    def session(self) -> SessionConfig: ...

    def save_session(self, config: SessionConfig) -> None: ...


class Rig(Protocol):
    """The operator's sign-in at the rig, which picks the panels' source."""

    @property
    def source(self) -> PanelSource: ...

    @property
    def can_sign_in(self) -> bool: ...

    @property
    def signed_in(self) -> bool: ...

    def status(self) -> str:
        """Who is signed in, or that the panels are offline."""
        ...

    def sign_in(self, parent: QWidget) -> None:
        """Let the operator sign in; the source changes when they do."""
        ...

    def sign_out(self) -> None:
        """Sign the operator out; raises ``PanelError`` when that fails."""
        ...


class LocalPanelSource:
    """The experiment's own ``config/configuration.json``, with the animals of ``db.json``.

    The frequency response table comes from its own file, shared by the
    experiments, when there is one.

    Raises ``InvalidConfigError`` for a file
    that exists but cannot be read.
    """

    def __init__(self, *, session: SessionConfig | None = None) -> None:
        self._path = get_run_config_path()
        self._session = (
            session
            if session is not None
            else (
                validate_config(SessionConfig, read_json_file(self._path), self._path)
                if self._path.exists()
                else SessionConfig()
            )
        )
        self.pending: SessionConfig | None = None
        self._hardware, self._version = read_hardware(create=True)
        try:
            self._table = FrequencyResponseTable.from_file()
        except ValueError as error:
            raise InvalidConfigError(
                f"the frequency response table is invalid: {error}"
            ) from error
        self._database = ConfigStore(get_database_path(), MXBIDatabase).value

    @property
    def animals_origin(self) -> str:
        return f"the animals in {get_database_path()}"

    @property
    def read_only(self) -> str:
        return ""

    @property
    def notice(self) -> str:
        return ""

    def hardware(self) -> MXBIModel:
        return self._hardware

    def save_hardware(self, hardware: MXBIModel) -> None:
        if self._table is not None:
            try:
                hardware = MXBIModel.model_validate(
                    {
                        **hardware.model_dump(),
                        "frequency_response_table": self._table.root,
                    }
                )
            except ValidationError as error:
                raise PanelError(
                    f"the frequency response table is invalid: {error}"
                ) from error
        try:
            self._version = save_hardware(hardware, self._version)
        except (OSError, InvalidConfigError) as error:
            raise PanelError(str(error)) from error
        self._hardware = hardware

    def experimenters(self) -> list[str]:
        return list(self._database.experimenter)

    def animals(self) -> tuple[AnimalOption, ...]:
        ids = {subject.name: subject.id for subject in self.session().subjects}
        return tuple(
            AnimalOption(name, tag, ids.get(name))
            for tag, name in self._database.animals.items()
        )

    def session(self) -> SessionConfig:
        return self._session

    def save_session(self, config: SessionConfig) -> None:
        try:
            replace_file(self._path, config.model_dump_json(indent=2).encode())
        except OSError as error:
            raise PanelError(str(error)) from error
        self._session = config
