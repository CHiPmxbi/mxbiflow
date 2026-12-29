# Writing `main`

```python
from pathlib import Path

from mxbiflow import SceneManager, set_base_path
from mxbiflow.cogsoma import parse_flags, report_failures, run_experiment
from mxbiflow.utils.logger import setup_logging


@report_failures
def main() -> None:
    set_base_path(Path.cwd())
    setup_logging()
    scenes = SceneManager()
    # Register experiment scenes here. Idle is built in.
    run_experiment(scenes, parse_flags(), experiment="TouchTraining")


if __name__ == "__main__":
    main()
```

No arguments opens the panels. Both launch paths read the same [JSON](configuration.md) via `--config PATH`.

`run_experiment` holds the shared hardware lock through finalization. It validates parameters, animals and hardware, starts requested recording and confirms any requested CogMatrix session before readiness. Normal completion saves progress to the input file and handles reports and uploads.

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

Declare a stable nonblank `experiment` in the entry point. Every stage in this run shares that name.

1. `game.play()` saves progress in the input file on normal completion.
2. When recording, `matrix.end()` saves and attempts the actual session end before preparing any files. A failed request stays on disk for retry.
3. `controller.finishing()` publishes the summary. Stop the camera with `camera.stop_after_play()`.
4. `matrix.finish(files, video)` attempts independent transfers. With no CogMatrix recording, export the video locally. Call `controller.finish()` for any report. GO handles remote configuration write-back after a normal exit.

A failed transfer does not stop the next step. `main` makes one
`Progress` and gives it to every service it opens. cogmote shows it from
`cogmote.finishing()` until the `with` block of `Cogmote` ends:

- the run summary (per animal: trials, accuracy, duration, stage levels) goes to
  cogmoteGO's `run-summary` broadcast;
- the steps of every service go to the device status as `steps`, with
  `state: finishing`, then `idle` after normal play even if a transfer failed;

cogmote shows both. `with FinishWindow(game, progress):` around the `finish` calls also
shows them on the rig's own screen, and 15 seconds longer when the block ends without an
error. Without it the rig shows nothing after the game, and the run ends as soon as the
steps are done.

After a local run, `show_summary(game)` shows the summary for 15 seconds, with a button
to close it and one to stop the countdown. `FinishWindow` has none, since an animal may
touch it.

The next run clears the steps and the summary. A crash marks the status `failed`
with a failed `run` step.
