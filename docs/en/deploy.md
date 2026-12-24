# Deploying an experiment

Provide a valid working directory and executable entry. Forward the single-use file from cogmoteGO to `uv run --locked main.py --request <path>`. Discovery lists the experiment name and nullable commit. Prepare hardware separately.

## Service

Run it as a systemd user service that cogmoteGO allows (`services` in its config), so
Start and Stop in cogmote control it. With `Type=notify` and `NotifyAccess=all`
(`uv run` starts Python as a child process), `systemctl start` waits until the game
loop is about to play: mxbiflow then sends `READY=1`, or, when the run does not start,
its reason as `STATUS=` before it exits with status 1.
Only `--request` uses pymoteGO Startup. Configure `NOTIFY_SOCKET` for that launch.
Missing or failed notification is an explicit error. A failed rejection never
replaces the original error. Once ready, a crash cannot reject startup again.
The local wizard and `--config` skip notifications even with a socket present. SIGTERM ends the game loop like the quit
command, so a stopped run is still ended and uploaded; before the game loop plays it
ends the process.
