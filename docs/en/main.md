# Experiment entry point

Register the scenes first. Entering the context prepares hardware and data. Only run starts a scene.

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

Pass an optional zero-argument `on_update` to `run` for every update, including idle time. The result contains only `path`, `started_at` and `ended_at`. Merge progress into the original document on success. Transfer files after leaving the context.
