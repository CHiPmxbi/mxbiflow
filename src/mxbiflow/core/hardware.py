"""Local hardware and the sibling lock shared with cogmoteGO."""

import fcntl
from collections.abc import Iterator
from contextlib import contextmanager
from hashlib import sha256
from pathlib import Path

from ..driver import MXBIModel
from .config_store import InvalidConfigError, decode_configuration, replace_file


def hardware_path() -> Path:
    return Path.home() / ".config/mxbi/hardware.json"


@contextmanager
def hardware_lock(*, edit: bool = False) -> Iterator[None]:
    path = hardware_path().with_suffix(".json.lock")
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        lock = path.open("ab")
    except OSError as error:
        raise InvalidConfigError(f"cannot open {path}: {error}") from error
    with lock:
        try:
            fcntl.flock(
                lock, (fcntl.LOCK_EX if edit else fcntl.LOCK_SH) | fcntl.LOCK_NB
            )
        except OSError as error:
            raise InvalidConfigError(f"hardware is busy: {error}") from error
        yield


def read_hardware(*, create: bool = False) -> tuple[MXBIModel, str | None]:
    path = hardware_path()
    try:
        data = path.read_bytes()
        return MXBIModel.model_validate(
            decode_configuration(data), extra="forbid"
        ), sha256(data).hexdigest()
    except FileNotFoundError as error:
        if create:
            return MXBIModel(), None
        raise InvalidConfigError(f"missing hardware file {path}") from error
    except (OSError, ValueError) as error:
        raise InvalidConfigError(f"invalid hardware file {path}: {error}") from error


def save_hardware(model: MXBIModel, version: str | None) -> str:
    with hardware_lock(edit=True):
        _, current = read_hardware(create=True)
        if current != version:
            raise InvalidConfigError(
                "hardware changed, reopen the panel and compare before saving"
            )
        data = model.model_dump_json(indent=2).encode()
        replace_file(hardware_path(), data)
        return sha256(data).hexdigest()
