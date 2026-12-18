# 远程控制

`game.play(remote_control=cogmote.remote_control)` 在本机的 cogmoteGO 上注册名为 `mxbiflow` 的命令代理（`pymotego.CommandProxy`），并在每一帧执行收到的命令。

连接时，命令代理会描述它接受的每个命令：名字、标题、可选的描述、参数的 JSON Schema、是否需要确认，以及它是否用来正常停止运行。cogmote 通过 cogmoteGO 的 `GET /api/proxies` 取得这些命令，为每个命令显示一个控件，并为它的参数显示一个表单。cogmoteGO 和 cogmote 都不需要知道 mxbiflow 有哪些命令。

命令是 `CommandRegistry`（`mxbiflow.commands`）中的 pydantic 模型。它把所有命令组成一个可辨识联合（discriminated union），在调用处理函数之前校验收到的每个命令。`mxbiflow.cogsoma` 负责向 cogmoteGO 描述这些命令，其中参数用 `model_json_schema()` 描述。mxbiflow 的内置命令和实验自己的命令以同样的方式注册，谁都没有特权。

cogmoteGO 没有运行时，游戏循环照常进行，`CommandProxy` 每秒尝试连接一次。

## 发送命令

向 cogmoteGO 的 `POST /api/proxies/mxbiflow/requests` 发送 `{"command": <name>, "params": {...}}`，需要 `control` 权限。未知的命令，以及不符合 schema 的参数，cogmoteGO 会直接返回 400，不会到达游戏循环。

回复是 `{"ok": bool, "message"?: string, "data"?: any}`。`ok: false` 表示参数无效、命令无法执行，或者处理函数出错，`message` 说明原因。

在设备上，可以通过本机回环地址发送：

```bash
curl -X POST http://127.0.0.1:9011/api/proxies/mxbiflow/requests \
  -H 'Content-Type: application/json' -d '{"command": "level_up"}'
```

## 内置命令

| 命令 | 参数 | 操作 |
| --- | --- | --- |
| `level_up` | | 提高当前动物在这个阶段的等级，最高为最后一级。 |
| `level_down` | | 降低当前动物在这个阶段的等级，最低为第一级。 |
| `next_stage` | | 切换到 session 的 `stage_order` 中的下一个阶段。 |
| `prev_stage` | | 切换到 session 的 `stage_order` 中的上一个阶段。 |
| `switch_stage` | `stage`：一个已注册的阶段 | 把当前动物切换到任意一个已注册的阶段。 |
| `reward` | `duration_ms`：1–10000 | 用奖励器 0 手动给一次奖励。 |
| `screenshot` | | 截图，保存到 session 的截图目录。 |
| `quit` | | 结束运行，和 `Esc` 相同；cogmote 会要求确认。它带有 `stop` 标记，所以要求停止实验时，cogmoteGO 发送的就是它。 |

等级和阶段的命令作用于当前在设备前的动物。如果命令无法执行，则什么都不会改变，并回复 `ok: false` 和原因。可能的原因有：设备前没有动物，阶段没有等级或没有这个等级，或者阶段顺序里没有更多的阶段。[键盘快捷键](shortcuts.md)执行的是同样的操作。

## 实验自己的命令

实验在 `init_gameloop` 之后、`game.play()` 之前，把自己的命令注册到 `game.commands`。处理函数得到校验过的参数模型，返回一个 `Reply`，返回 `None` 则表示 `ok`。如果处理函数抛出异常，会回复 `ok: false` 和异常的信息，运行继续进行。

处理函数在游戏循环的两帧之间执行，所以可以修改场景或 session 的状态，但是必须很快返回。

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

`params` 默认是 `NoParams`，也就是没有参数的命令。设置 `confirm=True` 后，cogmote 在发送之前会要求确认。名字必须符合 `^[A-Za-z0-9._-]{1,64}$`，并且不能与其他内置命令或实验的命令重复。
