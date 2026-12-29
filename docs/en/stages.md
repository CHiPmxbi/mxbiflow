# Writing a stage

Each stage is a `Scene`. mxbiflow creates one for every trial and gives it the run's
`MXBIFlow`, which has the session, the hardware and the timer; `Scene` keeps it as
`self._mxbiflow`:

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

## Configuration and levels

A stage describes itself with class attributes:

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

`StageConfig[LevelT]` gives each stage its fixed fields plus
`levels: tuple[LevelT, ...]`. A level is a
`StageLevel` with the fields you add; its `id` is 1, 2, 3, … in order, anything else is
refused, and `config.level(2)` returns a level:

```json
{"default": {"reward_duration_ms": 100, "levels": [{"id": 1, "target_size": 0.4}, {"id": 2, "target_size": 0.3}]}}
```

`config.json` maps `"default"` to the stage configuration and nothing else: an
animal's own defaults are in its configuration (`SubjectConfig.stages`), and a
template with other entries is refused. They hold only the fields that differ
and are merged over the default before validation:
`for_animal(TouchConfig, TouchscreenTraining.config_document(session), name)`.
Levels merge by `id`, so `{"levels": [{"id": 2, "target_size": 0.35}]}` changes one field of
level 2; every other list is replaced as a whole.
A stage without levels may use any pydantic model as `config_model`.

A stage that moves animals from level to level also says `progress = Levels`
(`mxbiflow.models.levels`); one without it has no levels. It needs the level table, and
registering a stage with only one of the two is an error. The scene reads and changes the
animal's level itself:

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

`level_up` and `level_down` return `False` and change nothing at the last and the first
level. An animal starts at level 1 in a stage it was not in during the run; only the
progress in its current stage is kept for the next run.

`config_document(session)` returns under `"default"` the stage's configuration in the
run's `stage_configs`, else the template's, with each animal's own defaults for the stage under its name, as
`set_stage_config` last changed them.

## Changing an animal's configuration

During a run the scheduler moves the stage, the stage moves the level, and the
experiment changes a stage's configuration for an animal with a typed object:

```python
config = for_animal(TouchConfig, TouchscreenTraining.config_document(session), name)
session.set_stage_config(config.model_copy(update={"reward_duration_ms": 80}))
```

`set_stage_config(new_config, *, animal=None, stage=None)` takes the current
animal and stage by default, raises `TypeError` unless `new_config` is an
instance of the stage's `config_model`, and keeps the fields that differ from
the stage default as the animal's own defaults.

## Local results

Call `session.add_trial()` once per trial. Returning animals get a new visit directory.

```python
from mxbiflow.infra import DataLogger
log = DataLogger(session, animal=animal.name, stage=self.name())
log.save(record)
```

`data/<date>/<run>/<animal>/<visit>/<stage>/result.jsonl`

Only accessing `log.path` creates the trial directory. Saving a row does not broadcast it.
