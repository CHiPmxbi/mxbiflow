# 与 cogmote 交换的数据

部署入口使用 `--request`，只读一次实验配置和可选的本次上下文。硬件始终从设备本机读取。参见[配置](configuration.md)。实验负责校验阶段和动物进度。

**设备上的面板。** 将 `COGMOTE_URL` 设为控制器根地址，`COGMOTE_CLIENT_ID` 设为已登记的公共客户端 ID，`COGMOTE_DEVICE_CODE` 设为设备编号。SDK 使用 Device Flow 登录，通过 `GET /api/devices/{code}/config` 读取配置，通过 `PUT /api/devices/{code}/operator/config` 提交revision 和完整 configuration。版本过期或设备正在运行时，服务端拒绝保存。面板保留已配置的动物，通过个人委托访问 `GET /api/subjects` 获取最多 50 个候选项，要求有名字且恰有一个 `rfid` 标签。

## 运行期间

启动时上报运行状态和 PID。通信失败只告警，服务端明确拒绝则停止启动。设备就绪后通知 systemd。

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

**进度写回** 正常结束后通过本地 `PUT /run/config` 发送原 configuration_id、原 revision 和完整 configuration，其中包括更新后的逐只进度。服务端核对动物名单、身份和授权。没有写回上下文、中止或崩溃时不写回。收尾时删除 trials 和 trials.schema 广播，保留 run-summary 到下一次运行开始。

**Session 报告。** 如果开启了 `send_report`，`cogmote.finish()` 会发送报告，内容是 session 的各项数字、动物的表格和 session 的详细信息，所有实验都一样。cogmote 返回一个链接，显示在发送报告的步骤里，并把报告通过邮件发给设备的订阅者。数据分析应该放在 CogMatrix 的分析流程中，而不是放在报告里。

**失败。** 如果 `Cogmote` 的 `with` 块因为错误而结束，崩溃报告会发送到 `POST /notifications`，它是纯文本，带有日志的末尾，最多 10 KB。被拒绝的运行不发送崩溃报告。状态显示为 `failed`，并带有一个失败的 `run` 步骤，不写回任何内容。从 cogmote 启动的运行被拒绝时，由 `@report_failures` 发送通知。
