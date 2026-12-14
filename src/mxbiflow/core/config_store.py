from pathlib import Path

from pydantic import BaseModel

from ..errors import RunRefused


class InvalidConfigError(RunRefused):
    """A configuration file exists but cannot be read; the message names it."""


class ConfigStore[T: BaseModel]:
    """A configuration file: a missing one starts from the defaults.

    A file that exists but cannot be read or validated raises
    :class:`InvalidConfigError`; loading never changes the file.
    """

    def __init__(self, config_path: Path, config_class: type[T]) -> None:
        self._config_path = config_path
        self._config_class = config_class
        self._config = self._load_config()

    @property
    def value(self) -> T:
        return self._config

    def _load_config(self) -> T:
        try:
            text = self._config_path.read_text(encoding="utf-8")
        except FileNotFoundError:
            return self._config_class()
        except OSError as error:
            raise InvalidConfigError(
                f"cannot read {self._config_path}: {error}"
            ) from error
        try:
            return self._config_class.model_validate_json(text)
        except ValueError as error:
            raise InvalidConfigError(
                f"{self._config_path} is invalid; fix or delete it: {error}"
            ) from error

    def save(self, data: T | None = None) -> None:
        if data is not None:
            self._config = data

        self._config_path.parent.mkdir(parents=True, exist_ok=True)
        try:
            self._config_path.write_text(
                self._config.model_dump_json(indent=4),
                encoding="utf-8",
            )
        except Exception as e:
            raise RuntimeError(
                f"Failed to save config file {self._config_path}: {e}"
            ) from e
