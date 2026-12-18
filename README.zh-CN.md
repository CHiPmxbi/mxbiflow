# mxbiflow

[English](README.md) | 简体中文

<!-- --8<-- [start:introduction] -->

mxbiflow 是为 MXBI、cagelab-2 等笼内训练设备设计的实验框架。

在笼内训练中，多只动物共用一台设备，每只动物都有自己的训练周期，需要经过很多次运行才能完成。mxbiflow 就是围绕这种情况设计的：它识别设备前的是哪只动物，让它从自己的阶段和进度继续，并把进度保留到下一次运行。

你只需要编写实验的各个阶段，其余的由 mxbiflow 负责：配置面板、窗口和硬件（奖励器、RFID 和光束检测器、眼动仪）、哪只动物进行哪个阶段，以及数据文件。

## 安装

mxbiflow 需要 Python 3.14，从 git 安装，并固定到一个 commit：

```shell
uv add "mxbiflow[log] @ git+https://github.com/CHiPmxbi/mxbiflow.git@<commit>"
```

它有两个依赖（pymoteGO、cogmatrix-python）是私有仓库，所以安装的机器需要有这两个仓库的读取权限。

## 一个小实验

一个阶段就是一个 `Scene`，mxbiflow 会为每个 trial 新建一个。在下面的例子里，动物触摸屏幕就会得到奖励。把它保存为 `main.py`：

```python
from pathlib import Path

from pygame import MOUSEBUTTONDOWN, Event, Surface

from mxbiflow import Scene, SceneManager, init_gameloop, set_base_path
from mxbiflow.core.configuration import Configuration
from mxbiflow.core.path import get_run_config_path
from mxbiflow.ui.run_end_window import show_summary
from mxbiflow.ui.wizard import run_wizard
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


def main() -> None:
    set_base_path(Path.cwd())
    setup_logging()
    scenes = SceneManager()
    scenes.register([Touch])

    if not run_wizard(scenes):  # the panels were closed
        return
    config = Configuration.read(get_run_config_path())
    game = init_gameloop(scenes, config.session, config.hardware)
    with game:  # opens the rig and starts the session
        game.play()
    show_summary(game)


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

上面的实验只在一台机器上运行。如果要从 cogmote 启动它，并把它记录到 CogMatrix，`main` 还需要使用 `mxbiflow.cogsoma`。[编写 `main`](docs/zh/main.md) 里有完整的 `main`，它同样可以在本地运行。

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

- [部署](docs/zh/deploy.md)：默认命令、manifest 和 systemd 服务
- [远程控制](docs/zh/remote-control.md)：内置命令，以及添加自己的命令
- [CogMatrix session](docs/zh/cogmatrix.md)：上传哪些内容、上传失败怎么办、摄像头录像
- [与 cogmote 交换的数据](docs/zh/cogmote.md)
