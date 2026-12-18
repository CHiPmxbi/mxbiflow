# 眼动追踪

mxbiflow 通过驱动层的 `eyetracker` 设备读取注视位置。具体的后端由插件提供（见下文），mxbiflow 自带的只有模拟眼动仪。真实的后端有自己的后台读取线程，所以游戏循环不会因为等待眼动仪而停住。

## 配置

硬件配置里可选的 `eyetrackers` 列表写明使用哪些眼动仪，例如 `{"type": "mock", "id": 0, "enabled": true}`。场景通过 `self._mxbiflow.mxbi.eyetracker` 访问眼动仪，没有配置时它是 `None`。mx-eye 眼动仪由私有的 `mxbiflow-mx-eye` 包支持，使用它的实验需要把这个包加入依赖。

## 数据流

```
Backend reader thread (mx-eye plugin)     Game.play() frame
  MxEye.read(timeout=poll_timeout)   ┌─ pygame events  → scene_manager.handle_event
  → keep the latest fresh sample     ├─ scene_manager.update(dt) → Scene.update(dt_s)
                                     ├─ aplayer.update / scheduler.update
                                     ├─ mxbiflow.update()          (FrameTimer only)
                                     └─ draw → apply_pending
```

读取线程保存最新的采样，`sample()` 会丢弃早于 `max_age_ms` 的采样，游戏循环只在需要时读取当前值。

为什么不把每个采样作为 pygame 事件发送？因为注视位置是连续的信号，有用的只是“最新值”。如果把 60–100 Hz 的数据流变成事件，事件队列会被塞满。事件适合表示偶尔发生的状态变化，例如设备事件（参见 `DetectorBridge`）。

mx-eye SDK 的订阅是异步的，所以在眼动仪开始发布数据之前启动实验，并不是错误，只是在采样到达之前，注视位置一直是 `None`。这个 SDK 没有兼容层，所以 `mxbiflow-mx-eye` 插件把 `py-mx-eye` 固定在驱动所使用的 SDK 版本上。

## 插件

插件包在 `mxbiflow.eyetrackers` 这个 entry point 组里提供一个 `EyetrackerPlugin`：

```toml
[project.entry-points."mxbiflow.eyetrackers"]
mx_eye = "mxbiflow_mx_eye:PLUGIN"
```

```python
from typing import Literal

from mxbiflow.driver.eyetracker import EyetrackerConfig, EyetrackerPlugin


class MxEyeEyetrackerModel(EyetrackerConfig):
    type: Literal["mx_eye"] = "mx_eye"
    host: str = "127.0.0.1"


PLUGIN = EyetrackerPlugin(model=MxEyeEyetrackerModel, create=make_mx_eye)
```

模型继承 `EyetrackerConfig`（`type`、`id`、`enabled`），`type` 的默认值就是硬件配置里使用的名字。`create` 根据一份配置创建 `Eyetracker`。

导入硬件模型时，mxbiflow 会加载所有已安装的插件，并用它们的模型校验 `eyetrackers` 列表。以下情况会直接报错：

- entry point 不是 `EyetrackerPlugin`；
- 两个插件使用同一个 `type`；
- 配置里的 `type` 没有任何已安装的插件提供。

因此，硬件配置的 JSON Schema 会列出已安装插件的眼动仪。

## 每一帧读取注视位置

场景在 `update(dt_s)` 里读取 `MXBIFlow.eye_sample`。如果这一帧没有可用的注视位置，它的值是 `None`：

| 情况 | `eye_sample` |
| --- | --- |
| 没有配置 `eyetracker`（或 `enabled: false`） | `None` |
| 眼动仪正在运行，检测到瞳孔 | 最新的 `EyeSample` |
| 还没有采样 | `None` |
| 已配置眼动仪，但它没有发布数据（离线或停止采集） | `None` |
| 最新的采样早于 `max_age_ms` | `None` |
| 采样流中断，或连不上眼动仪 | `None` |
| 这一帧没有检测到瞳孔（坐标为 NaN） | `None` |

需要注视位置的场景从自己的 `MXBIFlow` 读取它。没有采样时，场景需要把自己累计的值清零：

```python
from mxbiflow import MXBIFlow, Scene


class GazeDwell(Scene):
    def __init__(self, mxbiflow: MXBIFlow) -> None:
        super().__init__(mxbiflow)
        self._dwell_s = 0.0

    def update(self, dt_s: float) -> None:
        sample = self._mxbiflow.eye_sample
        if sample is None or not self._is_on_target(sample):
            self._dwell_s = 0.0
            return

        self._dwell_s += dt_s
        if self._dwell_s >= self._dwell_threshold_s:
            self._on_gaze_held()
```

如果 `update` 调用了辅助函数，应该把采样作为参数传给它。

## 坐标

`EyeSample.x`/`y` 是 mx-eye SDK 的帧中 `x`/`y` 字段给出的注视位置。帧里另外的 `pupil_x`/`pupil_y` 和 `cr_x`/`cr_y` 字段是原始的诊断数据，不会代替注视位置。如果 mx-eye 已经应用了屏幕校准，场景得到的就是校准后的屏幕坐标，mxbiflow 里不需要任何校准逻辑。

## 尚不支持

- **每帧固定的采样。** `eye_sample` 是实时读取的，所以如果 `update()` 和 `draw()` 之间有新采样到达，`draw()` 看到的值可能稍微新一些。如果以后需要一帧之内严格一致，可以让 `MXBIFlow` 在 `MXBIFlow.update()` 里每帧读取一次并缓存。这时 `Game.play()` 必须把 `mxbiflow.update()` 移到 `scene_manager.update(dt)` 之前，否则场景读到的是上一帧的值。场景本身不需要修改。
- **注视与停留检测。** 累计时间、判断是否命中和决定是否奖励，都由实验的场景负责。
- **注视记录。** 采样还不会保存到 session 的数据里。
