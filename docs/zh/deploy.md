# 部署实验

部署需要有效工作目录和可执行入口。入口将 cogmoteGO 的一次性文件传给 `uv run --locked main.py --config <path>`。设备实验摘要只有名称和可空的 commit。设备管理员需单独准备硬件文件。

入口负责托管启动。`COGMOTE_MANAGED=1` 和 `NOTIFY_SOCKET` 同时存在时，入口通过设备 SDK 通知一次就绪或拒绝。硬件配置留在本机。
