"""How a run starts: its flags and where its configuration comes from.

``main.py --config <path>`` takes the whole configuration from a file, as cogmote starts
a run. Without it the wizard opens (:func:`~mxbiflow.cogsoma.rig.run_rig_wizard`):
offline the panels use the experiment's own ``config/run.json``, and once the operator
signs in, cogmote's configuration. Every run leaves its configuration in
``config/run.json`` (:meth:`~mxbiflow.gameloop.game.Game.play`).
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from cyclopts import App, Parameter

from ..core.config_store import read_json_file, validate_config
from ..core.configuration import Configuration
from ..core.path import get_base_path, get_run_config_path
from ..scene import SceneManager
from .active_run import active_run
from .dto.remote import RemoteSessionConfig
from .manifest import experiment_manifest
from .rig import SavedLocally, SavedToCogmote, run_rig_wizard


@Parameter(name="*")
@dataclass(frozen=True, kw_only=True)
class RunFlags:
    """The command-line flags of a run."""

    config: Path | None = None
    """Take the whole configuration from this file, without the panels."""

    manifest: bool = False
    """Print the experiment manifest as JSON and exit, without a run."""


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


def print_manifest(scene_manager: SceneManager) -> None:
    """Print what cogmote needs to know of the experiment, as JSON."""
    manifest = experiment_manifest(scene_manager, get_base_path())
    print(manifest.model_dump_json(by_alias=True, indent=2))


def read_config(path: Path) -> Configuration | RemoteSessionConfig:
    """Return the configuration in the file ``path``.

    It is from cogmote when it has a ``cogsoma_config``, else the experiment's own.
    Raises :class:`~mxbiflow.core.config_store.InvalidConfigError`.
    """
    data = read_json_file(path)
    if isinstance(data, dict) and "cogsoma_config" in data:
        return validate_config(RemoteSessionConfig, data, path)
    return validate_config(Configuration, data, path)


def load_config(
    scene_manager: SceneManager, config_file: Path | None = None
) -> Configuration | RemoteSessionConfig | None:
    """Return the run's configuration, or ``None`` when the panels are closed.

    It comes from ``config_file``, else from the panels. A local run
    has a :class:`~mxbiflow.core.configuration.Configuration`, a run from cogmote a
    :class:`~mxbiflow.cogsoma.RemoteSessionConfig`. With the latter ``main`` has to open
    :class:`~mxbiflow.cogsoma.Cogmote`: the game loop refuses to play without it. Raises
    :class:`~mxbiflow.core.config_store.InvalidConfigError`.
    """
    run = active_run()
    if config_file is not None:
        # Until it is read, a file is taken to be from cogmote.
        run.remote = True
        configuration = read_config(config_file)
    else:
        match run_rig_wizard(scene_manager):
            case None:
                return None
            case SavedLocally():
                configuration = Configuration.read(get_run_config_path())
            case SavedToCogmote() as saved_to_cogmote:
                configuration = saved_to_cogmote.configuration
    run.remote = isinstance(configuration, RemoteSessionConfig)
    if run.remote:
        scene_manager.add_start_check(_check_cogmote)
    return configuration


def _check_cogmote() -> None:
    if active_run().cogmote is None:
        raise RuntimeError(
            "the configuration is from cogmote, but main does not open "
            "mxbiflow.cogsoma.Cogmote"
        )
