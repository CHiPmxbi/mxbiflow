# Writing `main`

The experiment's `main` puts a run together. This one runs from the panels, from a file
and from cogmote:

```python
from pathlib import Path

from mxbiflow import Scene, SceneManager, init_gameloop, set_base_path
from mxbiflow.cogsoma import (
    Camera,
    CogMatrix,
    Cogmote,
    CrashReports,
    RemoteSessionConfig,
    load_config,
    parse_flags,
    print_manifest,
    report_failures,
)
from mxbiflow.core.configuration import Configuration
from mxbiflow.infra.progress import Progress
from mxbiflow.models.session import Session
from mxbiflow.ui.run_end_window import FinishWindow, show_summary
from mxbiflow.utils.logger import setup_logging

STAGES: list[type[Scene]] = [Detect, Discriminate]


def files_to_upload(session: Session) -> list[Path]:
    files = [session.snapshot_path]
    for animal in session.animals:
        for stage in STAGES:
            files.append(
                session.animal_data_path(animal) / stage.name() / "result.jsonl"
            )
    return files


@report_failures
def main() -> None:
    # Prepare
    set_base_path(Path.cwd())
    setup_logging()
    scenes = SceneManager()
    scenes.register(STAGES)

    flags = parse_flags()
    if flags.manifest:
        print_manifest(scenes)
        return
    match load_config(scenes, flags.config):
        case Configuration() as config:
            run_local(scenes, config)
        case RemoteSessionConfig() as config:
            run_remote(scenes, config)
        case None:  # the panels were closed
            return


def run_local(scenes: SceneManager, config: Configuration) -> None:
    game = init_gameloop(scenes, config.session, config.hardware)
    with (
        game,  # opens the rig and starts the session
        CrashReports(game),  # a crash is sent to the subscribers
    ):
        game.play()
    show_summary(game)


def run_remote(scenes: SceneManager, config: RemoteSessionConfig) -> None:
    experiment_config = config.experiment_config
    cogsoma_config = config.cogsoma_config

    # Prepare
    game = init_gameloop(scenes, experiment_config.session, experiment_config.hardware)
    progress = Progress()  # the steps after the run, of every service
    with (
        game,  # opens the rig and starts the session
        Cogmote(game, cogsoma_config.cogmote, progress) as cogmote,
        CogMatrix(
            game.session,
            cogsoma_config.cogmatrix,
            progress,
            title=f"{cogmote.device_name} session {game.session.session_id}",
        ) as cogmatrix,
        Camera(game, cogsoma_config.camera, progress) as camera,
    ):
        # Run
        cogmote.started()  # systemd: the run started
        game.play(
            trial_publisher=cogmote.trial_publisher,  # each trial goes to cogmote
            remote_control=cogmote.remote_control,  # cogmote's commands
        )

        # Finish
        cogmote.finishing()  # cogmote: the summary and the steps after the run
        with FinishWindow(game, progress):  # optional: on the rig's screen too
            video = camera.stop()
            cogmote.finish()
            cogmatrix.finish(files_to_upload(game.session), video)


if __name__ == "__main__":
    main()
```

## Two layers

**mxbiflow** runs an experiment from a complete
configuration, `session` and `hardware`. It does not know where that came from or
where the data goes. **`mxbiflow.cogsoma`** does both for a run started through
cogmote, and the experiment's `main` uses it in the open: which data uploads, and
what happens after the run, is written there. Nothing else in mxbiflow imports it
(`tests/test_cogsoma_boundary.py`): `python -m mxbiflow` runs from the panels or a file on
this machine alone, and `python -m mxbiflow.cogsoma` is the same with cogmote.

## Where the configuration comes from

`load_config` takes the configuration from one source, picked once:

- **From a file**: `uv run main.py --config <path>` takes the whole configuration
  only from that file, without any dialog. cogmoteGO writes the file when cogmote
  starts the run; a copy of it starts the same configuration again (see
  [configuration.md](configuration.md)).
- **Started by hand**: `uv run main.py` opens the wizard: the device panel, then
  the experiment panel. The device panel keeps a configured serial port it does
  not find and waits: plug the reader in, choose another port or disable the
  detector. A screen size the display does not report is marked, but runs.
  - **Offline**, the default: the panels and the run use the experiment's own files
    only, never cogmoteGO or CogMatrix (cogmoteGO is only asked whether someone is
    signed in).
  - **Signed in**: **Sign in** on the device panel opens a dialog with a code and a
    QR code; cogmoteGO runs the operator's sign-in with their own account, which
    lasts until someone signs out. Both panels then read and save the device's
    configuration in cogmote as the operator: the hardware preset, the run
    settings, and which CogMatrix subjects take part with their stage and level.
    **Save** and **Continue** save all of it in one request or nothing. The
    operator is the experimenter and the CogMatrix session's operator, and the run
    is then a run from cogmote in every other way. A sign-in cogmoteGO already
    holds counts; whoever does not want it signs out.

## What `main` opens

`init_gameloop` checks the configuration against the hardware and the registered
stages (`mxbiflow.validation`) and puts the run's parts together. `with game` opens the
window and the hardware, then starts the session, which gives the run its number. The rig
closes and the session ends as soon as `game.play()` returns, or when the block ends
before it, such as when a service refuses the run. Hardware that does not open refuses
the run.

A local run has a `Configuration` and a run from cogmote a `RemoteSessionConfig`, which
`main` runs with `Cogmote`. `game.play()` gets what connects the run to cogmote:
without `trial_publisher` cogmote shows no trials, without `remote_control` it can send
no commands.

`main` opens the services in the same `with` statement, after `game`: they need the
session's number. When its block ends with an error,
each service cleans up after itself, the last opened first: `Camera` stops and exports
the recording, `CogMatrix` ends the session as `aborted`, and `Cogmote`
shows the device as failed and sends a crash report. A block that ends without the
service's `finish()` is a crash too. Nothing is uploaded or written back: the data stays
on the rig, where a person decides whether it is worth keeping.

`@report_failures` then tells the outside: a run that does not start
(`mxbiflow.errors.RunRefused`) is logged, its reason goes to systemd and, for a run
cogmote started (with `--config`), to the device's subscribers, and it exits with
status 1; a crash is logged, its reason goes to systemd, and it is raised again.

### After a failure

Once `game.play()` has started, the rig does not go back to the desktop after an error,
which would confuse the animals. The run ends at once and the services report it; then
the window stays open with the scene in the session's `fault_fallback`, a black screen
without one, until a person stops the run: cogmote's Stop, `q` on the rig, or SIGTERM.
The next run can start once this one is stopped.

- **A device failed:** a reward pump that cannot start, a disconnected RFID reader or a
  beam sensor that cannot be read. `game.play()` saves the running trial and raises
  `mxbiflow.errors.DeviceFailed`; cogmote shows which device failed and why. A corrupt
  frame from the RFID reader is only logged.
- **A stage or the game loop crashed:** the running trial is not saved.
- **`main` raised after `game.play()`:** the hardware is closed by then, so the screen is
  always black.

Choose a `fault_fallback` that needs no animal. One that fails gives way to the black
screen. The black screen has no button: choose `idle` for a rig without a keyboard that
is run by hand.

The rig does go back to the desktop when the run did not start, when its process was
killed, and after Ctrl+C. A failed step after the run, such as an upload, is no crash:
see [Run end](#run-end).

`with game, CrashReports(game):` sends the crash report of a local run, through the
rig's cogmoteGO. `Cogmote` does it for a run from cogmote.

## Run end

`cogmote.finishing()`, right after `game.play()`, shows the run ending in cogmote. Then
`main` finishes each service it opened, in the order it wants; what that takes is the
service's own business:

- `cogmote.finish()` saves where each subject's next run starts in cogmote, then sends
  the session report when `send_report` asks for it, however the run ended (cogmote's
  Stop, `q` on the rig, or SIGTERM);
- `cogmatrix.finish(files, video)` ends the session and uploads.

Finish cogmote first: the subjects' progress is then safe before a long upload. Each
call returns once its steps are done, without a confirm step, and
a failed step does not stop the next ones. Both show as one run end: `main` makes one
`Progress` and gives it to every service it opens. cogmote shows it from
`cogmote.finishing()` until the `with` block of `Cogmote` ends:

- the run summary (per animal: trials, accuracy, duration, stage levels) goes to
  cogmoteGO's `run-summary` broadcast;
- the steps of every service go to the device status as `steps`, with
  `state: finishing`, then `failed` when a step failed, else `idle`;

cogmote shows both. `with FinishWindow(game, progress):` around the `finish` calls also
shows them on the rig's own screen, and 15 seconds longer when the block ends without an
error. Without it the rig shows nothing after the game, and the run ends as soon as the
steps are done.

After a local run, `show_summary(game)` shows the summary for 15 seconds, with a button
to close it and one to stop the countdown. `FinishWindow` has none, since an animal may
touch it.

The next run clears the steps and the summary. A crash marks the status `failed`
with a failed `run` step.
