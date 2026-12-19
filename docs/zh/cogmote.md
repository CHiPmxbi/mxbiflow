# 与 cogmote 交换的数据

这里列出 mxbiflow 实验与 cogmote 之间交换的全部内容，以及双方都要遵守的规则。相关代码在 `mxbiflow.cogsoma.cogmote` 以及与它同级的 `dto`、`manifest`、`rig` 和 `failures` 中。

## 发送什么由谁决定？

由实验的 `main` 决定。mxbiflow 的核心完全不知道 cogmote 的存在，所以本地运行什么都不发送，只有打开了 `CrashReports` 时会发送崩溃报告。`main` 通过打开 `Cogmote` 来接入 cogmote，它的每个调用对应交换的一部分：

| `main` 中的调用 | cogmote 得到什么 |
|:--|:--|
| `@report_failures` | 运行被拒绝时的通知 |
| `print_manifest(scene_manager)` | manifest，部署时会运行 `main.py --manifest` |
| `load_config(scene_manager, flags.config)` | 读取运行的配置；没有文件时，设备上的面板可以编辑 cogmote 中的配置 |
| `with Cogmote(game, config.cogsoma_config.cogmote, progress) as cogmote` | 运行期间的设备状态、每个 trial 和命令；`with` 块结束时变为空闲或失败，崩溃时还有崩溃报告 |
| `cogmote.started()` | 没有；它告诉 systemd 运行已经开始 |
| `cogmote.finishing()` | 运行摘要，以及从这时起 `progress` 中运行结束后的各个步骤 |
| `cogmote.finish()` | 运行更新后的 session，以及 session 报告 |
| `with FinishWindow(game, progress)` | 没有；它在设备自己的屏幕上显示同样的步骤 |

来自 cogmote 的配置要用 `Cogmote` 运行。其他服务（`CogMatrix`、`Camera`）在同一个 `with` 语句中打开，使用同一个 `progress`，也以同样的方式在 `main` 中结束，这里不作介绍。

## 数据怎样传输？

所有数据都经过设备自己的 cogmoteGO，走本机回环地址，使用 pymoteGO。mxbiflow 从不直接调用 cogmote 的 API。cogmoteGO 对大多数内容只转发，不读取；需要检查的地方，下文会说明。

| 数据 | 方向 | cogmoteGO 中的路径 | mxbiflow 中的模型 | cogmote 中的模型 |
|:--|:--|:--|:--|:--|
| Manifest | 设备 → cogmote | 部署时写入，由 `POST /api/sync` 推送 | `ExperimentManifest` | `experiments/framework.ts` |
| 运行配置 | cogmote → 设备 | `--config` 指定的文件 | `RemoteSessionConfig` | `mxbi/run-configuration.ts` |
| 操作员编辑的配置 | 双向 | `GET`/`PUT /operator/config` | `RemoteSessionConfig` | `http/operator-config.ts` |
| 操作员 | 双向 | `POST /operator/sign-in`、`GET`/`DELETE /operator` | pymoteGO 的 `Operator` | |
| 设备状态 | 设备 → cogmote | `PATCH /status` | pymoteGO 的 `StatusPatch`、`Step` | `lib/devices.ts` 的 `TaskStatus` |
| Trial | 设备 → cogmote | `trials` 广播 | `TrialEvent` | `lib/trial-overlay.ts` |
| 表格提示 | 设备 → cogmote | `trials.schema` 广播 | `SchemaHint` | `lib/record-columns.ts` |
| 运行摘要 | 设备 → cogmote | `run-summary` 广播 | `SessionSummary` | `lib/run-end.ts` |
| 命令 | cogmote → 设备 | 命令代理 `mxbiflow` | `RemoteCommand` | 根据 schema 显示 |
| 更新后的 session | 设备 → cogmote | `PUT /run/config` | `SessionConfig`，用 pymoteGO 的 `Run` 发送 | `http/run-session.ts` |
| Session 报告 | 设备 → cogmote | `POST /reports` | pymoteGO 的报告内容块 | 报告页面 |
| 通知 | 设备 → cogmote | `POST /notifications` | 纯文本 | |

## 运行之前

**Manifest。** 部署时会运行 `main.py --manifest`，它以 JSON 输出 `ExperimentManifest`（按 `by_alias` 输出，所以阶段的 schema 字段名是 `schema`）。`manifest_version` 是 6。其中有 `session`、`hardware` 和 `cogsoma_config` 的 JSON Schema，以及每个阶段的名字、标题、描述、等级 ID（没有等级的阶段则没有）、schema 和 `template`。cogmote 会拒绝它不支持的版本。

schema 中的标记告诉 cogmote 的编辑器显示哪种选择器：`x-cogmatrix`（CogMatrix 中的记录：`protocol`、`repository`、`subject`）、`x-mxbi-stage` 和 `x-mxbi-subject`。标为 `readOnly` 的字段由 cogmote 填写。

**运行配置。** cogmote 生成配置，cogmoteGO 为这一次运行把它写成文件，`main` 用 `load_config` 读取：

```json
{
  "experiment_config": { "session": {}, "hardware": {} },
  "cogsoma_config": {
    "cogmote": { "configuration_id": "", "revision": "", "device_name": "", "send_report": false },
    "cogmatrix": { "url": "", "operator": {}, "protocol": {}, "repository": {} },
    "camera": { "capture_latency_ms": 0 }
  }
}
```

`experiment_config` 与本地运行读取的 `Configuration` 相同。未知的字段会导致配置被拒绝。实验无法运行的配置，是在启动时被拒绝，而不是在 cogmote 保存时，因为只有实验才能判断配置是否可用。

**设备上的面板。** 手动启动、没有 `--config` 时，`main` 会显示面板。操作员通过 cogmoteGO 用 CogID 登录后，面板用 `GET /operator/config` 读取设备的配置，用 `PUT /operator/config {revision, session, hardware}` 保存。没有登录时，面板编辑实验自己的文件。

如果 `revision` 已经过期，保存会以 `revision_stale` 被拒绝；如果有运行正在进行，则以 `run_active` 被拒绝。面板提供的动物包括配置中的动物；如果配置中有 CogMatrix，还包括 CogMatrix 为这台设备列出的动物（`DeviceAPI.list_subjects()`，使用 cogmoteGO 提供的 token），条件是它们有名字，并且 scheme 为 `rfid` 的标识符有且只有一个。

## 运行期间

**启动。** 打开 `Cogmote` 时，它会清空上一次运行的 trial 和摘要，并把状态改为 `running`，同时写入 `pid`、`session_id`（mxbiflow 的 session 编号，字符串形式）和 `started_at`，步骤为空。如果 cogmoteGO 拒绝或连不上，运行会被拒绝。游戏循环即将开始时，`cogmote.started()` 向 systemd 发送 `READY=1`。被拒绝的启动则发送 `STATUS=<reason>`，并以 1 退出，cogmote 会显示这个原因。

**每个 trial。** 场景调用 `self._mxbiflow.publish_trial(record, correct=...)`。它会更新状态中的 `subject` 和 `task`（`<stage>@<level>`，没有等级时是 `<stage>`），并向 `trials` 发布一个事件：

```json
{
  "trial_id": 7, "animal": "Mira", "stage": "detect", "level": 1, "correct": true,
  "level_trial_id": 3, "animal_session_id": 1, "animal_session_trial_id": 4,
  "session_id": 0,
  "record": { "response_latency_ms": 512.5 }
}
```

在没有等级的阶段，`level` 和 `level_trial_id` 是 `null`。`record` 是实验自己的记录，其中不含 `AnimalBaseInfo`，因为它的字段就在顶层。每当记录的模型改变，`trials.schema` 就会得到新的提示：

```json
{
  "version": 1,
  "columns": ["trial_id", "animal", "stage", "level", "correct", "record.response_latency_ms"],
  "fields": { "record.response_latency_ms": { "title": "Reaction time", "unit": "ms" } },
  "expanded": ["record"]
}
```

字段用点分隔的路径表示。列来自字段的 `json_schema_extra` 中的 `COLUMN`，标题来自字段的 `title`，`unit` 和 `decimals` 来自 `json_schema_extra`。不在 `expanded` 中的对象默认折叠。

与 trial 有关的请求在后台线程中发送，所以 cogmoteGO 变慢或不存在，都不会让游戏循环停住，失败的请求会写进日志。

**命令。** 游戏循环注册命令代理 `mxbiflow`，并附上每个命令的描述：名字、标题、描述、参数的 JSON Schema、是否需要确认，以及是否用来正常停止运行。cogmoteGO 按 schema 检查参数，回复是 `{ok, message, data}`。参见[远程控制](remote-control.md)。

## 运行之后

**运行摘要。** 游戏循环结束后，`cogmote.finishing()` 向 `run-summary` 发布一个 `SessionSummary`，包括 session 编号、时长，以及每只动物的 trial 数、正确率和各阶段的等级。

**步骤。** 状态显示为 `state: finishing`，并列出运行结束后的各个步骤，每个步骤是 `{name, label, state, done, total, unit, reason, url}`。其中 `state` 是 `waiting`、`running`、`done` 或 `failed`，上传时 `unit` 是 `bytes`。步骤来自 `main` 结束的每个服务，顺序与 `main` 中一致。`Cogmote` 的 `with` 块结束时，如果有步骤失败，状态变为 `failed`，否则变为 `idle`。这些步骤会一直保留到下一次运行开始。

**更新后的 session。** `cogmote.finish()` 把运行的整个 `session` 发回，其中每只动物的 `config` 就是它下一次运行的起点：`PUT /run/config {configuration_id, revision, session}`，前两个字段来自运行配置的 `cogsoma_config.cogmote`。cogmoteGO 只转发 `session`，只有 cogmote 读取它。

如果这份配置已经不是设备的当前配置，cogmote 会返回 409；如果它在运行开始之后被修改过，也会拒绝（`revision_stale`），不过使用中的配置会被锁定，正常情况下不会发生。`hardware` 不会发送，因为运行不会修改设备的预设。只有正常结束的运行才会写回。

**Session 报告。** 如果开启了 `send_report`，`cogmote.finish()` 会发送报告，内容是 session 的各项数字、动物的表格和 session 的详细信息，所有实验都一样。cogmote 返回一个链接，显示在发送报告的步骤里，并把报告通过邮件发给设备的订阅者。数据分析应该放在 CogMatrix 的分析流程中，而不是放在报告里。

**失败。** 如果 `Cogmote` 的 `with` 块因为错误而结束，崩溃报告会发送到 `POST /notifications`，它是纯文本，带有日志的末尾，最多 10 KB。被拒绝的运行不发送崩溃报告。状态显示为 `failed`，并带有一个失败的 `run` 步骤，不写回任何内容。从 cogmote 启动的运行被拒绝时，由 `@report_failures` 发送通知。

## 双方都要遵守的规则

- **没有值就省略或写 `null`，不写 `""`。** `default_scene`、`fault_fallback` 和 `unknown_animal_as` 等可选字段，没有选择时就省略。
- **CogMatrix 的 ID 是 UUID。** 动物、实验方案和存储仓库都用 `{id, name}` 引用。`id` 必须是 UUID，否则配置无效。
- **每个发送的字段都有人读取。** 没有人读取的字段要在两边都删除，不为“以后”预留。
- **每次运行都从干净的状态开始。** 它会清空上一次运行的 trial、摘要和步骤，不会重试以前的运行留下的任何内容。
- **运行期间发送的任何内容都不能让运行停止。** 只有启动时需要 cogmoteGO，之后的请求失败只会写进日志。
- **格式的改动在两边同时进行。** 不为旧格式保留兼容，mxbiflow、实验和 cogmote 一起部署。
