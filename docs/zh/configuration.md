# 配置

mxbiflow 每次运行使用一份配置，它包含运行一次实验所需的全部内容（`mxbiflow.core.configuration.Configuration`）。

```json
{
  "session": {
    "experimenter": "Ada",
    "subjects": [
      {
        "name": "Mira",
        "rfid_tag": "0001",
        "config": {"stage": "final", "progress": {"level": 1}, "stages": {"final": {"p1": 0.4}}}
      }
    ],
    "unknown_animal_as": "Mira",
    "stage_configs": {}
  },
  "hardware": {
    "rewarders": [{"type": "mock", "enabled": true}],
    "detectors": [{"type": "mock", "enabled": true}]
  }
}
```

- `session` 是 `SessionConfig`（`mxbiflow.models.session_config`），包括参加的动物和本次运行的设置，例如 `max_fps`（默认 30）。`stage_configs` 里是各阶段的配置，只有不使用 `config.json` 默认值的阶段才需要写。动物的 `id` 是它在 CogMatrix 中的 ID，mxbiflow 本身不读取它。
- `hardware` 是 `MXBIModel`（`mxbiflow.driver`）。

cogmote 发送的是 `RemoteSessionConfig`（`mxbiflow.cogsoma`）。它把上面的配置放在 `experiment_config` 下，再加上各个服务使用的 `cogsoma_config`。`python -m mxbiflow.cogsoma schema` 会输出它的 JSON Schema。没有 `cogsoma_config` 的文件就是本地运行，除此之外没有其他开关。

```json
{
  "experiment_config": {"session": {}, "hardware": {}},
  "cogsoma_config": {
    "cogmote": {"configuration_id": "…", "revision": "…", "device_name": "rig-3", "send_report": false},
    "cogmatrix": {
      "url": "https://matrix.example/api/graphql",
      "operator": {"issuer": "…", "subject": "…"},
      "protocol": {"id": "…", "name": "…"},
      "repository": {"id": "…", "name": "…"}
    },
    "camera": {"capture_latency_ms": 40}
  }
}
```

`cogsoma_config` 的每一部分对应 `main` 中同名的对象。`camera` 为 `null` 时不录像。`CogMatrix` 需要每只动物的 ID，以及它自己的全部四个字段，缺少任何一个都会拒绝运行。在 schema 中标为 `readOnly` 的字段由 cogmote 填写，其余的由操作员填写。

## 启动前的检查

mxbiflow 在运行开始之前检查整份配置，有任何一处不符合，运行就不会开始。检查的内容包括：

- 每个已注册阶段的配置；
- 每只动物自己的默认值合并到阶段配置之后的结果；
- 每只动物的进度是否与它的阶段相符；
- 所有阶段的名字；
- 未知的字段。它们会导致运行被拒绝，而不是被忽略。

操作员在 cogmote 中编辑的是同一份配置。带有标记的字段显示为选择器，其余字段以 JSON 编辑：`x-mxbi-stage` 表示一个已注册的阶段，`x-mxbi-subject` 表示配置中的一只动物，`x-cogmatrix` 表示 CogMatrix 中的一条记录。

## 动物

每只动物有名字、一个 RFID 标签和自己的配置。

`stage` 和 `progress` 是这只动物下一次运行的起点。在有等级的阶段，`progress` 是 `{"level": 2}` 这样的值；在没有等级的阶段，它是 `null`。`stages` 是这只动物自己的默认值，把阶段的名字对应到与该阶段配置不同的字段。这些内容都不保存在 CogMatrix 中。

运行过程中不会向 CogMatrix 查询动物，只使用配置里列出的动物。

### 没有读到标签怎么办？

RFID 并不可靠，但是设备前的每只动物都应该得到任务。所以，如果标签没有读到，或者不属于配置中的任何动物，就按 `unknown_animal_as` 指定的动物运行。这个参数必须填写，并且必须是配置中的一只动物。这期间的 trial 会记录在这只动物名下，`rfid.log` 保留读取记录。如果后来读到了配置中的动物，当前 trial 结束后就会切换到它。

### 从 cogmote 启动的运行

从 cogmote 启动的一次运行就是一个 session。它只取一次配置，来自 `--config` 文件或面板最后一次保存的内容。之后不会再向 cogmoteGO 询问配置，也不会与本地文件合并，或退回到本地文件。

如果运行无法开始，它会把原因作为严重级别的通知发出，并以状态码 1 退出。每次运行都会先清空 `trials` 广播，这样 cogmote 的页面就不会重放上一次运行。

## 硬件配置

设备的硬件（屏幕尺寸、奖励器、检测器、眼动仪，即 `mxbiflow.driver` 中的 `MXBIModel`）属于设备，而不属于某个实验。cogmote 为每台设备保存若干有名字的硬件预设，并把当前的预设作为 `hardware` 发送。本地运行时，硬件配置在 `config/run.json` 里，由设置向导的设备面板编辑。报告和 CogMatrix session 的标题使用设备在 cogmote 中的名字。

扬声器的频率响应表也是硬件配置的一部分。`frequency_response_table` 把纯音的频率对应到主音量，在预设中以表格形式填写，阶段从 `mxbi.aplayer.frequency_response_table` 读取。没有这张表时，它的值是 `None`，纯音按各自的音量播放。本地运行时，如果 `~/.config/mxbi/frequency_response_table.json` 存在，面板会从中读取这张表。
