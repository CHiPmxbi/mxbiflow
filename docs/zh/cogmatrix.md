# CogMatrix session

`cogmatrix.enabled` 默认关闭。启用时由设备 App B 使用实际动物 ID 和开始时间注册，结束时单独提交实际结束时间。

启用记录时必须指定 `cogmatrix.repository_id`。Session 与补传都使用首次明确指定的仓库。设备凭据留在本机。

启动前必须确认注册成功。响应丢失时以原 ID 核对并中止，不能作为成功实验补传。运行后断网则保留文件并补传到原 session。

## 上传哪些内容

作者在启动入口显式声明实验名，如 `run_experiment(scenes, parse_flags(), experiment="TouchTraining")`。自定义入口向 `init_gameloop` 传同名参数。快照和运行摘要中的名称跨阶段不变。

运行中可以调用 `matrix.upload([path])` 发送已写完的文件。传输失败时返回 False，保留失败路径。运行后先调用 `matrix.end()` 记录并提交结束时间。实验可以没有文件。需要上传时调用 `matrix.finish(files, video)`。逐文件校验，同名冲突不覆盖，不阻止其他文件上传。

`files` 是相对于数据目录的路径，可以从 session 取得：

| 路径 | 内容 | 在 CogMatrix 中的 asset |
| --- | --- | --- |
| `session.snapshot_path` | session 的快照，运行期间保持更新 | `session.json` |
| `session.animal_data_path(animal) / stage / "result.jsonl"` | 阶段用 `DataLogger(..., name="result")` 写入的内容 | `<animal>/<stage>/result.jsonl` |
| `session.screenshot_data_path` | 一个目录，包括其中的每个文件 | `screenshot/<file>` |

如果文件名事先无法知道，例如每个 trial 一张图片，就可以列出整个目录。asset 的名字是去掉日期和 session 编号之后的路径，所以 CogMatrix 需要允许用路径作为 data asset 的名字。

没有列出的文件留在设备上。列出的路径如果不存在，例如动物没有进行过的阶段，会被跳过并写进日志。不属于本次运行数据的路径会抛出异常。

默认结果中还包含 `subject-configs.json`，其中以动物的 ID 为键，记录每只动物下一次运行的起点，内容与保存到输入文件的相同。它只用于存档，CogMatrix 不解释其中的内容。

## 运行崩溃怎么办？

中止后保留已上传文件。实验结束后仍可继续追加。

## 上传失败怎么办？

因为网络或服务器错误而失败的请求，会在 5、15 和 45 秒后重试，已经上传的文件会跳过。如果是 CogMatrix 拒绝的内容，例如已有同名但内容不同的文件，则立即失败。session 的 ID 由设备决定，所以没有收到回复的请求可以重新发送，不会产生第二个 session。

如果最终还是失败，数据会留在设备上，设备的订阅者会收到一条说明原因的严重级别通知。之后的运行不会动这些数据。需要先找到原因，再到设备上的实验目录中手动上传：

```bash
uv run python -m mxbiflow.cogsoma upload             # 已记录的实验及待传项
uv run python -m mxbiflow.cogsoma upload 20261216-7  # 重试待传项
uv run python -m mxbiflow.cogsoma upload 20261216-7 20261216/7/late.csv  # 追加文件
```

断电后保留 `.mxbiflow/state/cogmatrix/` 下的原记录。已确认创建的 Session 可继续追加文件，即使没有保存结束时间也不会据此猜测实验结束。

## 启动的条件

启用记录时需要本地设备身份与服务地址。启动时通过 SDK 采集一次实验仓库去除凭据的地址、版本及本地修改标记。无 Git 时省略 `code`。

`session.json` 的 `config` 保存初始配置，`state.entry` 保存入口脚本或模块。结束进度另写回输入文件。历史快照可能缺少入口。已确认的旧记录沿用原 Session 补传，未确认的保留原件待核对。

运行和补传进程都要设置 `COGMATRIX_ENDPOINT`、`COGMATRIX_DEVICE_CLIENT_ID`、`COGMATRIX_DEVICE_KEY_ID` 和 `COGMATRIX_DEVICE_KEY_FILE`。密钥文件使用绝对路径，存放仅服务账号可读的设备 App Ed25519 私钥。补传固定原目标、App ID、session ID 和时间，更换目标或 App 会拒绝补传。

## 摄像头录像

如果启用 `record_video`，`Camera` 会在游戏循环期间录制设备自己的摄像头（`mxbiflow.cogsoma.camera`）。如果 MediaMTX 无法开始录制，运行会被拒绝，系统会发出严重级别的通知，并以状态码 1 退出。

摄像头画面由 MediaMTX 在路径 `live` 上提供，mxbiflow 通过 MediaMTX 的本机 API（`PATCH /v3/config/paths/patch/live`）打开和关闭录制。MediaMTX 把 fMP4 片段写入 `~/recordings/live/`，这由 `cagelab.cogmote` 的 `mediamtx` role 配置。

### 导出

运行结束后，mxbiflow 通过 MediaMTX 在 `127.0.0.1:9996` 上的回放服务，把录像导出为标准的 MP4，不重新编码。每个连续的录制时段是一个文件，以开始时间命名，所以如果视频流中断过，就会有多个文件。MediaMTX 写出的 MP4 超过 4 GiB 会损坏，因此预计超过 3 GiB 的时段会拆成几个文件。

每个 MP4 有一个 WebVTT 字幕文件，每个上报的 trial 对应一条字幕，内容是 trial、动物、`stage@level` 和结果。它们在实验结果之后上传到 session，名字是 `camera-<start>.mp4` 和 `.vtt`。CogMatrix 收到之后，原来的片段会被删除。

不记录到 CogMatrix 的实验改为调用 `camera.export(video)`。运行崩溃时，`Camera` 的 `with` 块结束后也会这样做。导出的文件留在设备上的 `<data root>/<date>/<session>/camera/` 中，可以通过 SSH 快速查看，原来的片段由 MediaMTX 按保留期限删除。

### 字幕的时间

字幕在视频中的时间，是 trial 的时间减去文件第一帧的拍摄时间。第一帧的拍摄时间等于文件的开始时间减去 `capture_latency_ms`，也就是画面从摄像头到达 MediaMTX 的延迟。这个延迟需要测量一次，方法是拍摄一个显示毫秒的时钟。

### 磁盘空间

上传结束之前，导出的文件保存在 `.mxbiflow/state/cogmatrix/` 下的运行记录里，原来的片段也还在，所以一次 session 需要的可用空间大约是录像大小的两倍。如果因为磁盘空间不足或回放服务没有运行而导出失败，运行结束后的步骤会显示出来，片段会保留，之后上传命令会重新导出。
