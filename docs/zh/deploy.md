# 部署实验

部署需要有效工作目录和可执行入口。入口将 cogmoteGO 的一次性文件传给 `uv run --locked main.py --request <path>`。设备实验摘要只有名称和可空的 commit。设备管理员需单独准备硬件文件。

## 服务

实验应该作为 systemd 用户服务运行，并且在 cogmoteGO 配置的 `services` 中列为允许的服务，这样 cogmote 的启动和停止按钮才能控制它。

服务使用 `Type=notify`，并且因为 `uv run` 以子进程启动 Python，还需要 `NotifyAccess=all`。这样 `systemctl start` 会一直等待，直到游戏循环即将开始，mxbiflow 这时发送 `READY=1`。如果运行没有启动，它会用 `STATUS=` 发送原因，然后以状态码 1 退出。仅 `--request` 使用 pymoteGO Startup。缺少 `NOTIFY_SOCKET` 或发送失败会报错，拒绝通知失败时仍保留启动失败的原始原因。就绪后发生故障不会再次拒绝启动。即使存在通知套接字，本地向导和 `--config` 也不发送启动通知。

SIGTERM 会像退出命令一样结束游戏循环，所以被停止的运行仍然会正常收尾并上传。如果游戏循环还没有开始，SIGTERM 直接结束进程。
