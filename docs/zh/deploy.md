# 部署实验

## 默认的命令

用 mxbiflow 编写的实验，不需要任何声明就可以部署和启动（cagelab/cogmote ADR 0005），因为框架提供了默认的命令：

| | 命令 |
| --- | --- |
| 安装 | `uv sync --locked` |
| manifest | `uv run --locked main.py --manifest` |
| 运行 | `uv run main.py --config {config}` |

cogmoteGO 在启动运行之前会写好配置文件，部署时 `{config}` 会被替换成这个文件的路径。如果运行命令里没有 `{config}`，部署就会失败。

需要修改某个命令时，在仓库根目录放一个 `cogmote.yaml`。它只覆盖其中写出的命令。命令写成参数列表，不经过 shell：

```yaml
run: [uv, run, --locked, main.py, --config, "{config}"]
```

`manifest` 也可以不是命令，而是仓库中某个已提交文件的路径，写成字符串。

修改命令需要提交一个 commit 并重新部署，所以设备上运行的始终是某个确定的 commit。

## Manifest

`uv run main.py --manifest` 以 JSON 输出实验的 manifest，然后退出，不打开窗口和硬件，也不开始运行。部署时，它会写入这个实验的条目，cogmote 从中读取选择器和编辑器需要的信息。它包括：

- `manifest_version` 和 `framework: mxbiflow`；
- `pyproject.toml` 中的名字和版本；
- `session`、`hardware` 和 `cogsoma_config` 的 JSON Schema；
- 按注册顺序排列的各个阶段，包括名字、标题、描述、等级、配置的 schema，以及模板，也就是 `config.json` 中的默认值。

这些 schema 由 pydantic 生成，保留其中的 `$ref`。

## 服务

实验应该作为 systemd 用户服务运行，并且在 cogmoteGO 配置的 `services` 中列为允许的服务，这样 cogmote 的启动和停止按钮才能控制它。

服务使用 `Type=notify`，并且因为 `uv run` 以子进程启动 Python，还需要 `NotifyAccess=all`。这样 `systemctl start` 会一直等待，直到游戏循环即将开始，mxbiflow 这时发送 `READY=1`。如果运行没有启动，它会用 `STATUS=` 发送原因，然后以状态码 1 退出（`mxbiflow.cogsoma.systemd`）。没有 `NOTIFY_SOCKET` 时，它什么都不发送。

SIGTERM 会像退出命令一样结束游戏循环，所以被停止的运行仍然会正常收尾并上传。如果游戏循环还没有开始，SIGTERM 直接结束进程。
