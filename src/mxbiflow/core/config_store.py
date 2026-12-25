import json
from decimal import Decimal
from math import isfinite
from pathlib import Path
from tempfile import NamedTemporaryFile

from pydantic import BaseModel

from ..errors import RunRefused, reasons


class InvalidConfigError(RunRefused):
    """A configuration file exists but cannot be read; the message names it."""


def _checked_float(token: str) -> float:
    value = float(token)
    if not isfinite(value) or Decimal(str(value)) != Decimal(token):
        raise ValueError("configuration number cannot round-trip through a float")
    return value


def decode_configuration(data: str | bytes) -> object:
    """Reject decimal precision loss before editing arbitrary stage settings."""
    return json.loads(data, parse_float=_checked_float, parse_constant=_checked_float)


def read_json_file(path: Path) -> object:
    """Return what the JSON file ``path`` holds; raises ``InvalidConfigError``."""
    try:
        return decode_configuration(path.read_bytes())
    except OSError as error:
        raise InvalidConfigError(
            f"cannot read the configuration {path}: {error.strerror}"
        ) from error
    except ValueError as error:
        raise InvalidConfigError(
            f"the configuration {path} is invalid: {error}"
        ) from error


def validate_config[T: BaseModel](config_class: type[T], data: object, path: Path) -> T:
    """Return ``data``, read from ``path``, as ``config_class``.

    Unknown fields are refused. Raises ``InvalidConfigError``.
    """
    try:
        return config_class.model_validate(data, extra="forbid")
    except ValueError as error:
        raise InvalidConfigError(
            f"the configuration {path} is invalid: {'; '.join(reasons(error))}"
        ) from error


class ConfigStore[T: BaseModel]:
    """A configuration file: a missing one starts from the defaults.

    A file that exists but cannot be read or validated raises
    ``InvalidConfigError``; loading never changes the file.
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


def replace_file(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    with NamedTemporaryFile(dir=path.parent, delete=False) as tmp:
        temp = Path(tmp.name)
        try:
            tmp.write(data)
            tmp.close()
            temp.replace(path)
        finally:
            temp.unlink(missing_ok=True)
