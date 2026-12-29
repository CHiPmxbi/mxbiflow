# mxbiflow

[English](README.md) | 简体中文

<!-- --8<-- [start:introduction] -->

mxbiflow 是为 MXBI、cagelab-2 等笼内训练设备设计的实验框架。

在笼内训练中，多只动物共用一台设备，每只动物都有自己的训练周期。mxbiflow 自动追踪每只动物的进度，并自动推进它的训练。

你只需要编写实验的各个阶段，其余的由 mxbiflow 负责：配置面板、窗口和硬件（奖励器、RFID 和光束检测器、眼动仪）、哪只动物进行哪个阶段，以及数据文件。

## 安装

Python 3.14 及以上版本，使用 uv 安装。框架只需本地依赖。

```shell
uv sync --locked
uv run python -c "import mxbiflow"
```

## 一个小实验

一个阶段就是一个 `Scene`，mxbiflow 会为每个 trial 新建一个。在下面的例子里，动物触摸屏幕就会得到奖励。把它保存为 `main.py`：

```python
from pathlib import Path

from pygame import MOUSEBUTTONDOWN, Event, Surface

from mxbiflow import Scene, SceneManager, set_base_path
from mxbiflow import Experiment
from mxbiflow.core.configuration import Configuration
from mxbiflow.core.path import get_run_config_path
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

    path = get_run_config_path()
    if run_wizard(scenes):
        config = Configuration.read(path)
        with Experiment(scenes, config.session) as experiment:
            result = experiment.run()
        config.with_subjects(experiment.session.subjects()).write(path)
        print(result.path)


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
