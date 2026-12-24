# Remote Control

Call `connect()` explicitly before entering the frame loop. Each frame polls up to ten commands with nonblocking `get_command()` and replies once per command. Disconnect at shutdown. Reconnect explicitly outside frames. SDK timeouts are milliseconds. Check ok even on HTTP 200. Never automatically replay an uncertain command.

## Choosing a reconnect point

`Cogmote.started()` attempts the first connection. In a custom experiment entry,
pass the existing `cogmote.remote_control` to your trial logic. Call this function
only where a trial can safely wait for a handshake. Pass `None` for local play.

```python
from mxbiflow.cogsoma.cogmote.remote_control import RemoteControl


def between_trials(remote: RemoteControl | None) -> None:
    if remote is not None:
        remote.connect()
```

A live connection keeps its registration. Following an offline start or a
service restart, only an explicit call reconnects. Scene changes, animal departure
and idle polling never reconnect. The framework serializes the parameter schema,
decodes command parameters before dispatch and sends JSON null for default reply data.

## Sending a command

`POST /api/proxies/mxbiflow/requests` on cogmoteGO (`control` level) with
`{"command": <name>, "params": {...}}`. cogmoteGO rejects unknown commands
and params that fail the schema with a 400 before they reach the game loop.
The reply is `{"ok": bool, "message"?: string, "data"?: any}`: `ok: false`
means the params were invalid, the command could not be done or the handler failed, and
`message` says why.

On the rig, through the loopback listener:

```bash
curl -X POST http://127.0.0.1:9011/api/proxies/mxbiflow/requests \
  -H 'Content-Type: application/json' -d '{"command": "level_up"}'
```

## Built-in commands

| Command | Params | Action |
| --- | --- | --- |
| `level_up` | | Level up in the current animal's stage, to its last level. |
| `level_down` | | Level down in the current animal's stage, to its first level. |
| `next_stage` | | Next stage in the session's `stage_order`. |
| `prev_stage` | | Previous stage in the session's `stage_order`. |
| `switch_stage` | `stage`: one of the registered stages | Move the current animal to any registered stage. |
| `reward` | `duration_ms`: 1–10000 | Give a manual reward on rewarder 0. |
| `screenshot` | | Save a screenshot to the session screenshot directory. |
| `quit` | | End the run, as `Esc` does; cogmote asks to confirm. It is marked `stop`, so cogmoteGO sends it when asked to stop the experiment. |

Level and stage commands act on the animal currently at the device. A command that
cannot be done changes nothing and replies `ok: false` with the reason: no animal is
present, the stage has no levels or no such level, or the stage order has no further stage. The
keyboard [shortcuts](shortcuts.md) run the same actions.

## Experiment commands

An experiment registers its own commands on `game.commands`, after `init_gameloop`
and before `game.play()`. A handler gets the validated params model and returns a `Reply`, or
`None` for `ok`; an exception replies `ok: false` with its message and the
run goes on. Handlers run in the game loop between frames, so they may change
scene or session state but must return quickly.

```python
from typing import Literal

from mxbiflow import Reply
from mxbiflow.gameloop import Game
from pydantic import BaseModel, Field


class HintParams(BaseModel):
    side: Literal["left", "right"] = Field(title="Side")


def register_commands(game: Game) -> None:
    session = game.session

    def show_hint(params: HintParams) -> Reply:
        ...
        return Reply(message=f"hint on the {params.side}")

    game.commands.command(
        "show_hint",
        title="Show hint",
        params=HintParams,
        description="Flash the correct target once.",
    )(show_hint)
```

`params` defaults to `NoParams` (a command without params); `confirm=True`
makes cogmote ask before sending. Names must be unique across built-in and
experiment commands and match `^[A-Za-z0-9._-]{1,64}$`.
