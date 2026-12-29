# 配置

本地 `--config` 文件示例

```json
{
  "enable_audio": false,
  "unknown_animal_as": "Mira",
  "subjects": [{"name": "Mira", "rfid_tag": "0001", "config": {"stage": "idle"}}]
}
```

启动至少需要一只动物。听觉实验需要启用音频。

## 动物

每只动物有名字、一个 RFID 标签和自己的配置。

`stage` 和 `progress` 是这只动物下一次运行的起点。在有等级的阶段，`progress` 是 `{"level": 2}` 这样的值；在没有等级的阶段，它是 `null`。`stages` 是这只动物自己的默认值，把阶段的名字对应到与该阶段配置不同的字段。这些内容都不保存在 CogMatrix 中。

运行过程中不会向 CogMatrix 查询动物，只使用配置里列出的动物。

### 没有读到标签怎么办？

RFID 并不可靠，但是设备前的每只动物都应该得到任务。所以，如果标签没有读到，或者不属于配置中的任何动物，就按 `unknown_animal_as` 指定的动物运行。这个参数必须填写，并且必须是配置中的一只动物。这期间的 trial 会记录在这只动物名下，`rfid.log` 保留读取记录。如果后来读到了配置中的动物，当前 trial 结束后就会切换到它。

## 硬件配置

`~/.config/mxbi/hardware.json` 是设备实际使用的 MXBIModel，包含 `camera.capture_latency_ms`。面板保存或远程应用预设都需要与当前版本匹配。遇到冲突请重新读取并比较。运行期间不能改硬件。保存预设或恢复实验都不会改写设备文件。

扬声器的频率响应表也是硬件配置的一部分。`frequency_response_table` 把纯音的频率对应到主音量，在预设中以表格形式填写，阶段从 `mxbi.aplayer.frequency_response_table` 读取。没有这张表时，它的值是 `None`，纯音按各自的音量播放。本地运行时，如果 `~/.config/mxbi/frequency_response_table.json` 存在，面板会从中读取这张表。

cogmoteGO 提供本地 JSON 文件的路径。框架在编辑前解析并校验，保留嵌套数组、空容器和 null，拒绝无法按原数值往返的浮点参数。正常写回仅序列化完整实验配置。

## 可选摄像头

本机硬件配置使用 `"camera":{"source":"live","backend":"usb"}` 或 `"backend":"rpiCamera"`。未配置时不访问摄像头。场景可调用 `flow.mxbi.camera.set_overlay("Trial 12")`，不得显示凭据。USB 采集进程读取原子替换的 `~/.config/mediamtx/overlay.txt`，树莓派原生路径使用短可打印 ASCII 文本。初始化和退出时清屏，录像启停独立于叠字。

进入 Experiment 后调用 `camera.start_recording()`。只允许在空闲的 fMP4 路径开录。退出自动停录，之后用 `camera.export()` 或 `mxbiflow.driver.export_recording(result.path)` 调用 FFmpeg 逐片转封装。保留 .camera-raw 和 .camera.json 供恢复。导出不完整时不要交付。监控时间检查给起始关键帧预留 1.25 秒，片间及结束允许 250 毫秒偏差，不保证曝光时间同步。
