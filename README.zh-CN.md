# mxbiflow

[English](README.md) | 简体中文

<!-- --8<-- [start:introduction] -->

mxbiflow 是为 MXBI、cagelab-2 等笼内训练设备设计的实验框架。

在笼内训练中，多只动物共用一台设备，每只动物都有自己的训练周期。mxbiflow 自动追踪每只动物的进度，并自动推进它的训练。

你只需要编写实验的各个阶段，其余的由 mxbiflow 负责：配置面板、窗口和硬件（奖励器、RFID 和光束检测器、眼动仪）、哪只动物进行哪个阶段，以及数据文件。

## 安装

本地 DEV 分支需要 Python 3.14 或更高版本和 uv。工作区根目录可以放在任意位置，请保持以下相对目录结构。

```text
cogsoma-ws/
  mxbi-ws/mxbiflow-auth-redesign/
  cogmote-ws/cogmote-auth-redesign/sdk/python/
  cogmote-ws/pymoteGO-auth-redesign/
  cogmatrix-ws/cogmatrix-python-auth-redesign/packages/sdk/
```

在 `mxbi-ws/mxbiflow-auth-redesign` 目录同步依赖并检查导入。

```shell
uv sync --locked
uv run python -c "import cogmatrix, cogmote, pymotego, mxbiflow"
```

`[tool.uv.sources]` 中的路径相对于 `pyproject.toml`。三个 SDK 都以可编辑模式安装，修改源码后下次运行即生效。`uv.lock` 锁定来自软件包索引的依赖，本地 SDK 的内容随工作树变化。正式发布前须将三个本地来源换为已发布的 SDK 版本，重新生成 `uv.lock`，并在没有相邻工作树的环境中验证安装。

## 一个小实验

一个阶段就是一个 `Scene`，mxbiflow 会为每个 trial 新建一个。在下面的例子里，动物触摸屏幕就会得到奖励。把它保存为 `main.py`：

```python
from pathlib import Path

from pygame import MOUSEBUTTONDOWN, Event, Surface

from mxbiflow import Scene, SceneManager, set_base_path
from mxbiflow.cogsoma import parse_flags, report_failures, run_experiment
from mxbiflow.utils.logger import setup_logging


class Touch(Scene):
    def start(self) -> None:
        self._running = True

    def quit(self) -> None:
        self._running = False

    def handle_event(self, event: Event) -> None:
        if event.type == MOUSEBUTTONDOWN:
            self._mxbiflow.mxbi.rewarder.give_reward(500)
            self._running = False  # ends the trial

    def update(self, dt_s: float) -> None: ...

    def draw(self, screen: Surface) -> None:
        screen.fill("darkgreen")


@report_failures
def main() -> None:
    set_base_path(Path.cwd())
    setup_logging()
    scenes = SceneManager()
    scenes.register([Touch])

    run_experiment(scenes, parse_flags())


if __name__ == "__main__":
    main()
```

```shell
uv run main.py
```

启动后，面板会让你选择硬件和参加实验的动物。如果电脑上没有这些硬件，可以选择模拟（mock）设备。可选的动物来自 `~/.config/mxbi/db.json`，所以需要先写好这个文件：

```json
{ "experimenter": ["me"], "animals": { "0001": "Mira" } }
```

使用模拟检测器时，按 `0` 让第一只动物来到设备前，按 `l` 让它离开，按 `q` 结束实验。

<!-- --8<-- [end:introduction] -->

## 从 cogmote 启动

同一入口支持本地 `--config` 和 cogmoteGO 的单次 `--request`。硬件保存在 `~/.config/mxbi/hardware.json`。录像、发送报告、记录到 CogMatrix 三项默认关闭。详见[编写 main](docs/zh/main.md)。

## 文档

以下页面和 API 参考都在 <https://mxbiflow-docs.cogsoma.org/zh/>。运行 `uv run --only-group docs python scripts/build_docs.py` 会把站点构建到 `site/`。

编写实验：

- [编写阶段](docs/zh/stages.md)：配置、等级和上报 trial 结果
- [编写 `main`](docs/zh/main.md)：配置从哪里来、使用哪些服务、实验结束时做什么
- [眼动追踪](docs/zh/eyetracking.md)
- [日志](docs/zh/logging.md)

运行实验：

- [本地运行](docs/zh/local-run.md)：设备上的各个文件
- [配置](docs/zh/configuration.md)：session、动物和硬件
- [键盘快捷键](docs/zh/shortcuts.md)

配合 cogmote 和 CogMatrix：

- [部署](docs/zh/deploy.md)：入口和 systemd 服务
- [远程控制](docs/zh/remote-control.md)：内置命令，以及添加自己的命令
- [CogMatrix session](docs/zh/cogmatrix.md)：上传哪些内容、上传失败怎么办、摄像头录像
- [与 cogmote 交换的数据](docs/zh/cogmote.md)
