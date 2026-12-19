# 本地运行

在没有登录的情况下执行 `uv run main.py`，会打开设置向导：MXBI 面板编辑硬件，实验面板编辑 session。本地运行不需要 cogmoteGO、cogmote 或 CogMatrix，适合在自己的电脑上开发和测试实验。

面板的初始内容来自这台设备的上一次运行，即使那次是从 cogmote 启动的。这是因为每次运行开始时，`game.play()` 都会把配置保存到 `config/run.json`，结束后再连同动物的进度保存一次。其中不包含 `cogsoma_config`，所以本地运行不会上传或报告任何内容。

反过来则不行：cogmote 不知道本地运行，它的下一次运行会按 cogmote 记录的进度覆盖这个文件。

| 内容 | 位置 |
| --- | --- |
| 配置：session 和硬件 | `<experiment>/config/run.json` |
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

## 本地运行不做什么

本地运行不向 cogmoteGO 发送运行数据，所以没有设备状态、trial、运行摘要、命令代理、CogMatrix session 和上传、摄像头录像和报告。只有崩溃时例外：如果 `main` 打开了 `CrashReports`，就会发送崩溃报告，设备则停在[出故障之后](main.md#出故障之后)的画面，直到有人停止运行。trial 数据仍然保存在 `<experiment>/data`，结束后的窗口会显示运行摘要。

如果运行崩溃，或者上面的某个文件存在但无效，原因会写进日志，程序随即退出。无效的文件不会被默认值替换，需要手动修复或删除。
