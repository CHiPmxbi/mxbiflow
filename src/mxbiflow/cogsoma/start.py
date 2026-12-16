"""How a run starts: its flags and where its configuration comes from (#350).

``main.py --config <path>`` takes the whole configuration from a file, as cogmote
starts a run. Without it the wizard opens
(:func:`~mxbiflow.cogsoma.rig.run_rig_wizard`, #318): offline the panels use the
experiment's own ``config/run.json``, and once the operator signs in, cogmote's
configuration.
"""

from collections.abc import Sequence
from dataclasses import dataclass
from pathlib import Path

from cyclopts import App, Parameter

from ..core.path import get_base_path, get_run_config_path
from ..driver import MXBIModel
from ..models.session import Session, SessionConfig
from ..scene import SceneManager
from .active_run import active_run
from .config.manifest import experiment_manifest
from .dto.remote import RemoteConfig, RemoteConfiguration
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


@dataclass(frozen=True)
class LoadedConfiguration:
    """The configuration of a run, and the file it came from."""

    configuration: RemoteConfiguration
    path: Path | None
    """``None`` when the panels saved it to cogmote."""

    @property
    def session(self) -> SessionConfig:
        return self.configuration.session

    @property
    def hardware(self) -> MXBIModel:
        return self.configuration.hardware

    @property
    def remote(self) -> RemoteConfig | None:
        """Whom the run reports to and where its data goes; ``None`` in a local run."""
        return self.configuration.remote

    def keep_subjects(self, session: Session) -> None:
        """Write where each subject's next run starts back to the file (#307)."""
        if self.path is None:
            raise RuntimeError("the configuration is in cogmote, not in a file")
        self.configuration.with_subjects(session.subjects()).write(self.path)


def load_config(
    scene_manager: SceneManager, config_file: Path | None = None
) -> LoadedConfiguration | None:
    """Return the run's configuration, or ``None`` when the panels are closed.

    It comes from ``config_file``, else from the panels. A configuration with
    ``remote`` needs ``main`` to open :class:`~mxbiflow.cogsoma.cogmote.Cogmote`; the
    game loop refuses to play without it. Raises
    :class:`~mxbiflow.core.config_store.InvalidConfigError`.
    """
    run = active_run()
    if config_file is not None:
        # Until it is read, a file is taken to be from cogmote.
        run.remote = True
        loaded = LoadedConfiguration(RemoteConfiguration.read(config_file), config_file)
    else:
        match run_rig_wizard(scene_manager):
            case None:
                return None
            case SavedLocally():
                path = get_run_config_path()
                loaded = LoadedConfiguration(RemoteConfiguration.read(path), path)
            case SavedToCogmote(configuration):
                loaded = LoadedConfiguration(configuration, None)
    run.remote = loaded.remote is not None
    if run.remote:
        scene_manager.add_start_check(_check_cogmote)
    return loaded


def _check_cogmote() -> None:
    if active_run().cogmote is None:
        raise RuntimeError(
            "the configuration is from cogmote, but main does not open "
            "mxbiflow.cogsoma.Cogmote"
        )
