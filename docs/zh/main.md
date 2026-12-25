# 编写 `main`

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
    run_experiment(scenes, parse_flags())


if __name__ == "__main__":
    main()
```

无参数时打开面板。`--config` 读取独立的实验参数，`--request` 读取 cogmoteGO 的单次请求。两者互斥，显式文件错误会拒绝启动。详见[配置](configuration.md)。

`run_experiment` 在实验期间持有硬件共享锁。参数、动物、硬件、启用的录像和 CogMatrix 注册全部确认后才保存本次实验配置并通知就绪。正常结束后更新进度，按授权写回，并处理报告和补传。

### 出故障之后

`game.play()` 开始之后如果出错，设备不会回到桌面，以免动物困惑。运行立刻结束，各个服务当场报告，然后窗口保持打开，显示会话的 `fault_fallback` 指定的画面，没有指定时是黑屏，直到有人停止运行：cogmote 的停止按钮、设备上的 `q` 键，或者 SIGTERM。停止之后才能开始下一次运行。

- **设备出故障**：奖励泵无法启动、RFID 读卡器断开，或者读不到光束传感器。`game.play()` 会保存当前的 trial，并抛出 `mxbiflow.errors.DeviceFailed`，cogmote 会显示是哪个设备出了故障，以及原因。读卡器收到一帧损坏的数据时，只写日志。
- **阶段或主循环崩溃**：不保存当前的 trial。
- **`main` 在 `game.play()` 之后抛出错误**：这时硬件已经关闭，所以总是显示黑屏。

`fault_fallback` 请选一个不需要动物在场的画面。它自己出错时，会换成黑屏。黑屏上没有按钮，所以手动运行而又没有键盘的设备，请选 `idle`。

运行没有启动、进程被杀掉，或者按了 Ctrl+C 时，设备仍然会回到桌面。运行之后的某个步骤失败，例如上传，不算崩溃，见[运行结束](#运行结束)。

`with game, CrashReports(game):` 通过设备上的 cogmoteGO 发送本地运行的崩溃报告。从 cogmote 启动的运行由 `Cogmote` 发送。

## 运行结束

`game.play()` 之后紧接着调用 `cogmote.finishing()`，cogmote 就会显示运行正在收尾。然后 `main` 依次结束它打开的各个服务，顺序由 `main` 决定，具体要做哪些事由服务自己负责：

- `cogmote.finish()` 先把每只动物下一次运行的起点保存到 cogmote。如果配置中开启了 `send_report`，再发送 session 报告。无论运行是怎样结束的（cogmote 的 Stop、设备上的 `q` 或 SIGTERM），都是如此。
- `cogmatrix.finish(files, video)` 结束 session 并上传数据。

建议先结束 cogmote，因为上传可能很久，这样动物的进度在上传之前就已经保存好了。每个调用在自己的步骤完成后返回，不需要确认。某个步骤失败，也不会影响后面的步骤。

这些步骤合在一起显示为一次收尾，所以 `main` 只创建一个 `Progress`，并把它传给打开的每个服务。从 `cogmote.finishing()` 开始，到 `Cogmote` 的 `with` 块结束为止，cogmote 会一直显示：

- **运行摘要**：每只动物的 trial 数、正确率、时长和各阶段的等级，发布到 cogmoteGO 的 `run-summary` 广播；
- **步骤**：所有服务的步骤，写在设备状态的 `steps` 里。这时状态是 `state: finishing`，结束后如果有步骤失败就变为 `failed`，否则变为 `idle`。

如果用 `with FinishWindow(game, progress):` 包住这些 `finish` 调用，设备自己的屏幕上也会显示这些内容。`with` 块正常结束后，窗口再停留 15 秒。没有它，游戏结束后设备上不显示任何内容，步骤一完成，程序就退出。

本地运行结束后，`show_summary(game)` 显示 15 秒摘要，窗口上有两个按钮，一个关闭窗口，一个停止倒计时。`FinishWindow` 没有按钮，因为动物可能会碰到屏幕。

下一次运行开始时，会清除这些步骤和摘要。如果运行崩溃，设备状态为 `failed`，并带有一个失败的 `run` 步骤。
