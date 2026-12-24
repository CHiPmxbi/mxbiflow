# 远程控制

在进入帧循环前显式调用 `connect()`。每帧通过 `get_command()` 非阻塞取出至多十条命令，执行后逐条回复，退出时 `disconnect()`。断线后只能在帧外显式重连。SDK 超时单位是毫秒。HTTP 200 仍需检查 ok，执行结果未知时不要自动重发。

## 实验作者选择重连时机

启用远控时，`Cogmote.started()` 首次连接。自定义实验入口把已有的 `cogmote.remote_control` 交给实验自己的 trial 逻辑。仅在本轮允许等待握手时调用下例，未启用时传 `None`。

```python
from mxbiflow.cogsoma.cogmote.remote_control import RemoteControl


def between_trials(remote: RemoteControl | None) -> None:
    if remote is not None:
        remote.connect()
```

连接仍有效时不会重复注册。启动离线或设备服务重启后，只有显式调用才会重新连接。切换场景、动物离场及空闲轮询均不会触发连接。框架将命令模型生成的 Schema 编码为 JSON 文本，分派前解码参数，回复时将默认 data 编码为 JSON null。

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
