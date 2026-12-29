# 本地运行

在没有登录的情况下执行 `uv run main.py`，会打开设置向导：MXBI 面板编辑硬件，实验面板编辑 session。本地运行不需要 cogmoteGO、cogmote 或 CogMatrix，适合在自己的电脑上开发和测试实验。

正常结束后原子更新指定文件。拒绝启动或实验中崩溃时保留原文件。

| 内容 | 文件 |
| --- | --- |
| 实验配置 | `<experiment>/config/configuration.json` |
| 本机硬件 | `~/.config/mxbi/hardware.json` |
| 实验人员和动物 | `~/.config/mxbi/db.json` |
| 设置向导的设置 | `<experiment>/config/mxbi_panel.json` |
| 频率响应表 | `~/.config/mxbi/frequency_response_table.json` |

## 动物从哪里来

动物和人员由本地文件提供。

```json
{ "experimenter": ["me"], "animals": { "0001": "Mira", "0002": "Kiwi" } }
```
