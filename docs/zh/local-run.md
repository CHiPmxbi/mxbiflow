# 本地运行

在没有登录的情况下执行 `uv run main.py`，会打开设置向导：MXBI 面板编辑硬件，实验面板编辑 session。本地运行不需要 cogmoteGO、cogmote 或 CogMatrix，适合在自己的电脑上开发和测试实验。

接受启动时保存配置，正常结束再保存更新后的进度。拒绝启动不替换已接受的配置。恢复时保留开关，不继承临时授权。启用 CogMatrix 记录时需要新的请求和授权。

| 内容 | 文件 |
| --- | --- |
| 实验配置 | `<experiment>/config/configuration.json` |
| 本机硬件 | `~/.config/mxbi/hardware.json` |
| 实验人员和动物 | `~/.config/mxbi/db.json` |
| 设置向导的设置 | `<experiment>/config/mxbi_panel.json` |
| 频率响应表 | `~/.config/mxbi/frequency_response_table.json` |

## 动物从哪里来

`db.json` 列出实验人员，并把每个 RFID 标签对应到一只动物的名字。实验面板只能保存其中列出的动物。它是 CogMatrix 中动物信息在设备上的副本，用于无法访问 CogMatrix 的时候：

- 从 cogmote 启动的运行，会把它的动物和实验人员加进来；
- 操作员登录后，面板会把 CogMatrix 提供的动物加进来。

两边不一致时，以 CogMatrix 为准：新加入的动物会替换名字或标签与它相同的动物。已有的动物不会自动删除，所以在 CogMatrix 中删除的动物会一直留在这里，需要手动删除。每只动物必须有且只有一个 RFID 标签，如果一个名字对应多个标签，运行会被拒绝。

```json
{ "experimenter": ["me"], "animals": { "0001": "Mira", "0002": "Kiwi" } }
```

本地运行默认不连接外部服务。启用录像或报告需相应的本地服务。
