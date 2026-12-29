# 编写入口

先注册场景。进入上下文时打开硬件并准备目录。调用 run 才启动场景。

```python
from pathlib import Path
from mxbiflow import Experiment, set_base_path
from mxbiflow.core.configuration import Configuration
from mxbiflow.core.path import get_run_config_path
from mxbiflow.ui.wizard import run_wizard

set_base_path(Path.cwd())
path = get_run_config_path()
if run_wizard(scenes):
    config = Configuration.read(path)
    with Experiment(scenes, config.session) as experiment:
        result = experiment.run()
    config.with_subjects(experiment.session.subjects()).write(path)
    print(result.path)
```

可选的 `on_update` 是每次更新都会调用的无参函数，包括等待动物时。结果只有 `path`、`started_at` 和 `ended_at`。入口在正常结束后将进度合回原配置，释放资源后再上传。
