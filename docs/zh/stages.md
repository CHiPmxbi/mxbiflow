# 编写阶段

每个阶段都是一个 `Scene`。mxbiflow 为每个 trial 新建一个，并把本次运行的 `MXBIFlow` 传给它，从中可以取得 session、硬件和计时器。`Scene` 把它保存为 `self._mxbiflow`：

```python
class MyScene(Scene):
    def __init__(self, mxbiflow: MXBIFlow) -> None:
        super().__init__(mxbiflow)
        self._animal = self._mxbiflow.session.require_current_animal()

    def start(self) -> None: ...
    def quit(self) -> None: ...
    def handle_event(self, event: Event) -> None: ...
    def update(self, dt_s: float) -> None: ...
    def draw(self, screen: Surface) -> None: ...
```

## 配置和等级

阶段用类属性描述自己：

```python
class TouchLevel(StageLevel):
    target_size: float


class TouchConfig(StageConfig[TouchLevel]):
    reward_duration_ms: int = Field(
        gt=0, title="Reward duration", json_schema_extra={"unit": "ms"}
    )


class TouchscreenTraining(Scene):
    title = "Touchscreen training"
    description = "Touch a single target at the centre."
    config_model = TouchConfig
    config_template = Path(__file__).parent / "config.json"
```

`StageConfig[LevelT]` 包含阶段的固定字段，以及等级表 `levels: tuple[LevelT, ...]`。每个等级是一个 `StageLevel`，再加上自己定义的字段。等级的 `id` 必须依次是 1、2、3……，否则配置会被拒绝。`config.level(2)` 返回对应的等级：

```json
{"default": {"reward_duration_ms": 100, "levels": [{"id": 1, "target_size": 0.4}, {"id": 2, "target_size": 0.3}]}}
```

`config.json` 里只有 `"default"` 一项，它的值就是阶段的配置；含有其他项的模板会被拒绝。每只动物自己的默认值放在这只动物的配置里（`SubjectConfig.stages`），只写与阶段配置不同的字段。校验之前，它们会合并到阶段配置上：`for_animal(TouchConfig, TouchscreenTraining.config_document(session), name)`。

等级按 `id` 合并，所以 `{"levels": [{"id": 2, "target_size": 0.35}]}` 只修改等级 2 的一个字段。其他列表都是整个替换。没有等级的阶段可以用任意 pydantic 模型作为 `config_model`。

如果阶段要让动物逐级推进，还需要声明 `progress = Levels`（`mxbiflow.models.levels`）。没有声明的阶段就没有等级。`progress = Levels` 和等级表必须同时存在，只有其中一个时，注册阶段会报错。动物的等级由场景自己读取和修改：

```python
class TouchscreenTraining(Scene):
    config_model = TouchConfig
    config_template = Path(__file__).parent / "config.json"
    progress = Levels

    def __init__(self, mxbiflow: MXBIFlow) -> None:
        super().__init__(mxbiflow)
        animal = mxbiflow.session.require_current_animal()
        self._levels = animal.current_stage.require_levels()  # self._levels.level

    def quit(self) -> None:
        if self._passed():
            self._levels.level_up(last_level=self._config.last_level)
```

已经在最后一级时，`level_up` 返回 `False`，不做任何改变；在第一级时，`level_down` 也是如此。动物在本次运行中第一次进入某个阶段时，从等级 1 开始。只有当前阶段的进度会保留到下一次运行。

`config_document(session)` 返回一份字典。`"default"` 下是阶段的配置：本次运行的 `stage_configs` 里有就用它，否则用模板里的。每只动物的名字下是它在这个阶段的默认值，包括 `set_stage_config` 最近一次的修改。

## 修改动物的配置

运行期间，调度器决定动物在哪个阶段，阶段决定动物的等级。如果实验要修改某只动物的阶段配置，需要传入一个有类型的配置对象：

```python
config = for_animal(TouchConfig, TouchscreenTraining.config_document(session), name)
session.set_stage_config(config.model_copy(update={"reward_duration_ms": 80}))
```

`set_stage_config(new_config, *, animal=None, stage=None)` 默认修改当前动物的当前阶段。`new_config` 必须是该阶段 `config_model` 的实例，否则抛出 `TypeError`。与阶段默认值不同的字段会保存为这只动物自己的默认值。

运行正常结束后，每只动物的配置都会写回：

- 所有运行都写回 `config/configuration.json`；
- 从 cogmote 启动的运行，还会通过 cogmoteGO 把整个 session 发给 cogmote（`PUT /run/config`）。这是运行结束后的第一个步骤。

中止或崩溃的运行不写回任何内容，所以下一次运行的起点和这次相同。

## 上报 trial

每个 trial 结束后，场景上报一次结果：

```python
self._mxbiflow.publish_trial(result, correct=is_correct)
```

mxbiflow 会更新 cogmoteGO 里的设备状态（动物和 `stage@level`，没有等级时只有阶段），这样 cogmote 的设备页面就能实时显示运行情况。同时，它把这条记录发布到 `trials` 广播。事件的顶层是 trial 的上下文：`trial_id`、`animal`、`stage`、`level`、`correct`、`AnimalBaseInfo` 的其余字段和 `session_id`。记录本身放在 `record` 下，其中不含 `AnimalBaseInfo` 字段，因为它的内容已经在顶层。

mxbiflow 还会根据记录的模型，生成 cogmote 实时数据表的显示提示，并发布到 `trials.schema`（`mxbiflow.cogsoma.cogmote.trial_event`）。提示来自字段的 `title`，以及 `json_schema_extra` 里的 `unit`、`decimals` 和 `COLUMN`（默认显示为一列）：

```python
from mxbiflow.models import COLUMN

response_latency_ms: float | None = Field(
    None,
    title="Reaction time",
    json_schema_extra={"unit": "ms", "decimals": 0, **COLUMN},
)
```

也可以传入普通的字典，它会原样发布，但没有显示提示。不应计入正确率的 trial，传入 `correct=None`。

请求在后台线程中发送。连不上 cogmoteGO 时，请求会记入日志并丢弃，游戏循环继续运行。

实验与 cogmote 之间交换的全部内容，以及双方都要遵守的规则，参见[与 cogmote 交换的数据](cogmote.md)。
