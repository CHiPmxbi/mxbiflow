# 部署实验

部署需要有效工作目录和可执行入口。入口将 cogmoteGO 的一次性文件传给 `uv run --locked main.py --config <path>`。设备实验摘要只有名称和可空的 commit。设备管理员需单独准备硬件文件。

## 服务

实验应该作为 systemd 用户服务运行，并且在 cogmoteGO 配置的 `services` 中列为允许的服务，这样 cogmote 的启动和停止按钮才能控制它。

服务使用 `Type=notify`，并且因为 `uv run` 以子进程启动 Python，还需要 `NotifyAccess=all`。这样 `systemctl start` 会一直等待，直到游戏循环即将开始，mxbiflow 这时发送 `READY=1`。如果运行没有启动，它会用 `STATUS=` 发送原因，然后以状态码 1 退出。仅当同时设置 `COGMOTE_MANAGED=1` 和 `NOTIFY_SOCKET` 时通知启动结果。拒绝通知失败仍保留原始错误。

SIGTERM 会像退出命令一样结束游戏循环，所以被停止的运行仍然会正常收尾并上传。如果游戏循环还没有开始，SIGTERM 直接结束进程。
