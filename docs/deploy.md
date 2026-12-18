# Deploying an experiment

## What an experiment gets by default

An experiment written with mxbiflow declares nothing to be deployed and started
(cagelab/cogmote ADR 0005). Its framework gives the defaults:

| | Command |
| --- | --- |
| install | `uv sync --locked` |
| manifest | `uv run --locked main.py --manifest` |
| run | `uv run main.py --config {config}` |

Deploying replaces `{config}` with the path of the file cogmoteGO writes before
it starts the run; a run command without it fails the deploy.

To change one, put a `cogmote.yaml` in the repository's root. It overrides what it
names, as an argument list that doesn't go through a shell:

```yaml
run: [uv, run, --locked, main.py, --config, "{config}"]
```

`manifest` may also be the path of a committed file instead of a command, as a string.

Changing a command takes a commit and a deploy, so what runs is always a commit.

## Manifest

`--manifest` (`uv run main.py --manifest`) prints the experiment's manifest as
JSON and exits without a window, hardware or run. Deploying writes it to the
experiment's entry, and cogmote reads it for its pickers and editors. It holds
`manifest_version`, `framework: mxbiflow`, the name and version from
`pyproject.toml`, the JSON Schemas of `session`, `hardware` and `cogsoma_config`, and the stages in
registration order with their name, title, description, levels, configuration schema
and template, the default in `config.json`. The schemas are as pydantic writes them,
with `$ref`.

## Service

Run it as a systemd user service that cogmoteGO allows (`services` in its config), so
Start and Stop in cogmote control it. With `Type=notify` and `NotifyAccess=all`
(`uv run` starts Python as a child process), `systemctl start` waits until the game
loop is about to play: mxbiflow then sends `READY=1`, or, when the run does not start,
its reason as `STATUS=` before it exits with status 1 (`mxbiflow.cogsoma.systemd`).
Without `NOTIFY_SOCKET` it sends nothing. SIGTERM ends the game loop like the quit
command, so a stopped run is still ended and uploaded; before the game loop plays it
ends the process.
