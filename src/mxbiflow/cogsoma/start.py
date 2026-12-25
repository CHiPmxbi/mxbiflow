"""Explicit, mutually exclusive run inputs. No content-based dispatch."""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from cyclopts import App, Parameter
from pymotego import Startup

from ..core.config_store import InvalidConfigError, decode_configuration
from ..core.configuration import Configuration
from ..core.hardware import read_hardware
from ..core.path import get_run_config_path
from ..models.session_config import SessionConfig
from ..scene import SceneManager
from .dto.remote import CogsomaConfig, RemoteSessionConfig
from .rig import SavedLocally, SavedToCogmote, run_rig_wizard


@Parameter(name="*")
@dataclass(frozen=True, kw_only=True)
class RunFlags:
    """The command-line flags of a run."""

    config: Path | None = None
    """Read reusable experiment parameters without hardware or authorization."""

    request: Path | None = None
    """Read a single-use request from cogmoteGO."""


NO_FLAGS = RunFlags()


def parse_flags(argv: Sequence[str] | None = None) -> RunFlags:
    """Return the flags in ``argv``, the command line by default.

    ``--help`` and an unknown flag exit.
    """
    app = App(
        help="Run the experiment.",
        version_flags=[],
        default_parameter=Parameter(negative=()),
        result_action="return_value",
    )

    @app.default
    def parse(flags: RunFlags = NO_FLAGS) -> RunFlags:
        return flags

    flags = app(argv)
    if flags is None:  # --help was printed
        raise SystemExit(0)
    return flags


def check_flags(config: Path | None, request: Path | None) -> None:
    if config is not None and request is not None:
        raise InvalidConfigError("--config and --request are mutually exclusive")


def read_request(path: Path) -> RemoteSessionConfig:
    try:
        request = Startup().read_request(path)
        return RemoteSessionConfig(
            configuration=SessionConfig.model_validate(
                decode_configuration(request.configuration), extra="forbid"
            ),
            context=CogsomaConfig.model_validate(request.context or {}, extra="forbid"),
        )
    except (OSError, ValueError) as error:
        raise InvalidConfigError(
            f"cannot read the configuration {path}: {error.strerror if isinstance(error, OSError) else error}"
        ) from error


def load_config(
    scene_manager: SceneManager,
    config_file: Path | None = None,
    *,
    request: Path | None = None,
) -> Configuration | RemoteSessionConfig | None:
    check_flags(config_file, request)
    if request is not None:
        return read_request(request)
    if config_file is not None:
        return Configuration.read(config_file)
    match run_rig_wizard(scene_manager):
        case None:
            return None
        case SavedLocally(pending=pending) if pending is not None:
            return Configuration(session=pending, hardware=read_hardware()[0])
        case SavedLocally():
            return Configuration.read(get_run_config_path())
        case SavedToCogmote() as saved:
            return Configuration(
                session=saved.configuration, hardware=read_hardware()[0]
            )
