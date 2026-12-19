# 编写 `main`

实验的 `main` 把一次运行的各个部分组合起来。下面这个 `main` 可以从面板、配置文件或 cogmote 启动：

```python
from pathlib import Path

from mxbiflow import Scene, SceneManager, init_gameloop, set_base_path
from mxbiflow.cogsoma import (
    Camera,
    CogMatrix,
    Cogmote,
    CrashReports,
    RemoteSessionConfig,
    load_config,
    parse_flags,
    print_manifest,
    report_failures,
)
from mxbiflow.core.configuration import Configuration
from mxbiflow.infra.progress import Progress
from mxbiflow.models.session import Session
from mxbiflow.ui.run_end_window import FinishWindow, show_summary
from mxbiflow.utils.logger import setup_logging

STAGES: list[type[Scene]] = [Detect, Discriminate]


def files_to_upload(session: Session) -> list[Path]:
    files = [session.snapshot_path]
    for animal in session.animals:
        for stage in STAGES:
            files.append(
                session.animal_data_path(animal) / stage.name() / "result.jsonl"
            )
    return files


@report_failures
def main() -> None:
    # Prepare
    set_base_path(Path.cwd())
    setup_logging()
    scenes = SceneManager()
    scenes.register(STAGES)

    flags = parse_flags()
    if flags.manifest:
        print_manifest(scenes)
        return
    match load_config(scenes, flags.config):
        case Configuration() as config:
            run_local(scenes, config)
        case RemoteSessionConfig() as config:
            run_remote(scenes, config)
        case None:  # the panels were closed
            return


def run_local(scenes: SceneManager, config: Configuration) -> None:
    game = init_gameloop(scenes, config.session, config.hardware)
    with (
        game,  # opens the rig and starts the session
        CrashReports(game),  # 崩溃时通知设备的订阅者
    ):
        game.play()
    show_summary(game)


def run_remote(scenes: SceneManager, config: RemoteSessionConfig) -> None:
    experiment_config = config.experiment_config
    cogsoma_config = config.cogsoma_config

    # Prepare
    game = init_gameloop(scenes, experiment_config.session, experiment_config.hardware)
    progress = Progress()  # the steps after the run, of every service
    with (
        game,  # opens the rig and starts the session
        Cogmote(game, cogsoma_config.cogmote, progress) as cogmote,
        CogMatrix(
            game.session,
            cogsoma_config.cogmatrix,
            progress,
            title=f"{cogmote.device_name} session {game.session.session_id}",
        ) as cogmatrix,
        Camera(game, cogsoma_config.camera, progress) as camera,
    ):
        # Run
        cogmote.started()  # systemd: the run started
        game.play(
            trial_publisher=cogmote.trial_publisher,  # each trial goes to cogmote
            remote_control=cogmote.remote_control,  # cogmote's commands
        )

        # Finish
        cogmote.finishing()  # cogmote: the summary and the steps after the run
        with FinishWindow(game, progress):  # optional: on the rig's screen too
            video = camera.stop()
            cogmote.finish()
            cogmatrix.finish(files_to_upload(game.session), video)


if __name__ == "__main__":
    main()
```

## 两层

**mxbiflow** 按一份完整的配置（`session` 和 `hardware`）运行实验。它不知道配置从哪里来，也不知道数据到哪里去。对于通过 cogmote 启动的运行，这两件事由 **`mxbiflow.cogsoma`** 负责。实验的 `main` 直接调用它，所以上传哪些数据、运行结束后做什么，都写在 `main` 里，一眼就能看到。

mxbiflow 的其他部分都不导入 `mxbiflow.cogsoma`（由 `tests/test_cogsoma_boundary.py` 检查）。`python -m mxbiflow` 从面板或文件启动，只在本机运行；`python -m mxbiflow.cogsoma` 做同样的事，但会连接 cogmote。

## 配置从哪里来

`load_config` 只从一个来源取得配置，并且只选择一次：

- **来自文件**：`uv run main.py --config <path>` 的整份配置只来自这个文件，不显示任何对话框。从 cogmote 启动时，cogmoteGO 会写好这个文件。用它的副本可以按同样的配置再运行一次（参见[配置](configuration.md)）。
- **手动启动**：`uv run main.py` 打开设置向导，先是设备面板，然后是实验面板。如果找不到已配置的串口，设备面板会保留它并等待，这时可以插上读卡器、选择其他串口，或者停用这个检测器。如果显示器没有报告所选的屏幕尺寸，面板会标出来，但仍然可以运行。
    - **离线**（默认）：面板和运行都只使用实验自己的文件，不使用 cogmoteGO 或 CogMatrix，只会向 cogmoteGO 询问是否有人登录。
    - **已登录**：设备面板上的 **Sign in** 会打开一个对话框，显示代码和二维码。操作员用自己的账户登录，登录由 cogmoteGO 处理，直到有人退出登录。

登录之后，两个面板都以操作员的身份读取和保存这台设备在 cogmote 中的配置，包括硬件预设、运行设置，以及哪些 CogMatrix 动物参加、各自的阶段和等级。**Save** 和 **Continue** 在一个请求里保存全部内容，要么全部成功，要么都不保存。操作员就是实验人员，也是 CogMatrix session 的操作员。除此之外，这次运行与从 cogmote 启动的运行完全相同。

> 注意，cogmoteGO 里已有的登录同样有效。如果不想使用它，需要先退出登录。

## `main` 打开了什么

`init_gameloop` 根据硬件和已注册的阶段检查配置（`mxbiflow.validation`），然后把运行的各个部分组合起来。`with game` 打开窗口和硬件，再开始 session，这时运行才有自己的编号。硬件打不开时，这次运行会被拒绝。`game.play()` 返回后，硬件立即关闭，session 随之结束。如果还没运行到 `game.play()`，`with` 块就结束了，例如某个服务拒绝了这次运行，也是如此。

本地运行得到的是 `Configuration`，从 cogmote 启动的运行得到的是 `RemoteSessionConfig`，后者由 `main` 配合 `Cogmote` 运行。把运行与 cogmote 连接起来的是传给 `game.play()` 的两个参数：没有 `trial_publisher`，cogmote 就看不到 trial；没有 `remote_control`，cogmote 就不能发送命令。

服务需要 session 的编号，所以 `main` 在同一个 `with` 语句里打开它们，放在 `game` 之后。如果 `with` 块因为错误而结束，每个服务会自己清理，后打开的先清理：

1. `Camera` 停止录制，并导出录像；
2. `CogMatrix` 以 `aborted` 结束 session；
3. `Cogmote` 把设备显示为失败，并发送崩溃报告。

如果没有调用服务的 `finish()`，`with` 块就结束了，也算崩溃。崩溃时不会上传或写回任何内容，数据留在设备上，由人决定是否值得保留。

最后，`@report_failures` 把失败告诉外部：

- **运行没有启动**（`mxbiflow.errors.RunRefused`）：原因写进日志并发给 systemd，然后以状态码 1 退出。如果运行是从 cogmote 启动的（带有 `--config`），设备的订阅者也会收到通知。
- **运行崩溃**：错误写进日志，原因发给 systemd，然后重新抛出异常。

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
