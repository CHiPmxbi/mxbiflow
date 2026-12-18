# CogMatrix session

从 cogmote 启动的运行是否记录到 CogMatrix，取决于实验的 `main` 是否打开 `CogMatrix`。校准或测试硬件时不需要记录，不打开它，就没有 session，也不会上传任何内容。

记录由设备自己完成，使用 cogmoteGO 在本机回环地址上提供的 CogMatrix token（`mxbiflow.cogsoma.CogMatrix`）。打开 `CogMatrix` 时，它用 `create_from_device` 创建 session，其中包括：

- 配置中的每只动物；
- 在 cogmote 中选择的实验方案，并以实验仓库的 git 版本作为它的实现；
- 配置中的操作员。

如果这时连不上 CogMatrix，运行照常开始，session 在运行结束后再创建。

## 上传哪些内容

运行结束后，`cogmatrix.finish(files, video)` 结束 session，并把文件上传到在 cogmote 中选择的存储仓库，先上传 `main` 列出的文件，再上传摄像头录像。

`files` 是相对于数据目录的路径，可以从 session 取得：

| 路径 | 内容 | 在 CogMatrix 中的 asset |
| --- | --- | --- |
| `session.snapshot_path` | session 的快照，运行期间保持更新 | `session.json` |
| `session.animal_data_path(animal) / stage / "result.jsonl"` | 阶段用 `DataLogger(..., name="result")` 写入的内容 | `<animal>/<stage>/result.jsonl` |
| `session.screenshot_data_path` | 一个目录，包括其中的每个文件 | `screenshot/<file>` |

如果文件名事先无法知道，例如每个 trial 一张图片，就可以列出整个目录。asset 的名字是去掉日期和 session 编号之后的路径，所以 CogMatrix 需要允许用路径作为 data asset 的名字。

没有列出的文件留在设备上。列出的路径如果不存在，例如动物没有进行过的阶段，会被跳过并写进日志。不属于本次运行数据的路径会抛出异常。

正常结束的运行还会上传 `subject-configs.json`，其中以动物的 ID 为键，记录每只动物下一次运行的起点，内容与写回 cogmote 的相同。它只用于存档，CogMatrix 不解释其中的内容。

## 运行崩溃怎么办？

崩溃的运行不上传任何内容，它的 session 以 `aborted` 结束。崩溃报告会写明数据在设备上的位置，摄像头录像在 `camera/` 中。CogMatrix 显示这个 session 仍在等待数据，所以不会对它开始分析。

## 上传失败怎么办？

因为网络或服务器错误而失败的请求，会在 5、15 和 45 秒后重试，已经上传的文件会跳过。如果是 CogMatrix 拒绝的内容，例如已有同名但内容不同的文件，则立即失败。session 的 ID 由设备决定，所以没有收到回复的请求可以重新发送，不会产生第二个 session。

如果最终还是失败，数据会留在设备上，设备的订阅者会收到一条说明原因的严重级别通知。之后的运行不会动这些数据。需要先找到原因，再到设备上的实验目录中手动上传：

```bash
uv run python -m mxbiflow.cogsoma upload             # the runs CogMatrix does not have completely, and why
uv run python -m mxbiflow.cogsoma upload 20261216-7  # upload what CogMatrix lacks of one
```

如果设备断电，或者进程被强制结束，则什么都来不及发送，CogMatrix 会一直显示 session 正在运行。上面的命令也会列出这样的运行。用它处理其中一个时，它以 `aborted` 结束 session，并输出数据所在的位置。这个命令与实验之间只共用运行的记录，它保存在 `.mxbiflow/state/cogmatrix/` 下。

## 启动的条件

无法记录的运行不会启动。如果配置中缺少实验方案、存储仓库、操作员或 CogMatrix 地址，或者实验没有 git 版本，运行就会被拒绝。

设备必须先存在于 CogMatrix 中，它的运行才能被记录。管理员用设备的 cogmote 代码创建它，CogMatrix 再根据创建 session 的 token，把 session 关联到对应的设备。在此之前，CogMatrix 会拒绝每次运行的 session，通知里会写明需要创建的代码。设备创建之后，可以用上传命令补录这些运行。

设备需要的是提供设备 REST API 的 CogMatrix 版本。

## 摄像头录像

如果 `cogsoma_config` 中有 `camera`，`Camera` 会在游戏循环期间录制设备自己的摄像头（`mxbiflow.cogsoma.camera`）。如果 MediaMTX 无法开始录制，运行会被拒绝，session 先以 `aborted` 结束，然后发出严重级别的通知，并以状态码 1 退出。

摄像头画面由 MediaMTX 在路径 `live` 上提供，mxbiflow 通过 MediaMTX 的本机 API（`PATCH /v3/config/paths/patch/live`）打开和关闭录制。MediaMTX 把 fMP4 片段写入 `~/recordings/live/`，这由 `cagelab.cogmote` 的 `mediamtx` role 配置。

### 导出

运行结束后，mxbiflow 通过 MediaMTX 在 `127.0.0.1:9996` 上的回放服务，把录像导出为标准的 MP4，不重新编码。每个连续的录制时段是一个文件，以开始时间命名，所以如果视频流中断过，就会有多个文件。MediaMTX 写出的 MP4 超过 4 GiB 会损坏，因此预计超过 3 GiB 的时段会拆成几个文件。

每个 MP4 有一个 WebVTT 字幕文件，每个上报的 trial 对应一条字幕，内容是 trial、动物、`stage@level` 和结果。它们在实验结果之后上传到 session，名字是 `camera-<start>.mp4` 和 `.vtt`。CogMatrix 收到之后，原来的片段会被删除。

不记录到 CogMatrix 的实验改为调用 `camera.export(video)`。运行崩溃时，`Camera` 的 `with` 块结束后也会这样做。导出的文件留在设备上的 `<data root>/<date>/<session>/camera/` 中，可以通过 SSH 快速查看，原来的片段由 MediaMTX 按保留期限删除。

### 字幕的时间

字幕在视频中的时间，是 trial 的时间减去文件第一帧的拍摄时间。第一帧的拍摄时间等于文件的开始时间减去 `capture_latency_ms`，也就是画面从摄像头到达 MediaMTX 的延迟。这个延迟需要测量一次，方法是拍摄一个显示毫秒的时钟。

### 磁盘空间

上传结束之前，导出的文件保存在 `.mxbiflow/state/cogmatrix/` 下的运行记录里，原来的片段也还在，所以一次 session 需要的可用空间大约是录像大小的两倍。如果因为磁盘空间不足或回放服务没有运行而导出失败，运行结束后的步骤会显示出来，片段会保留，之后上传命令会重新导出。
