# Eye Tracking

mxbiflow reads gaze through the `eyetracker` device of the driver layer. The
backends come from plugins (below); mxbiflow ships only the mock tracker. A
real backend owns a background reader thread; the game loop never blocks on
the tracker.

## Configuration

The optional `eyetrackers` list of the hardware configuration names the trackers, for
example `{"type": "mock", "id": 0, "enabled": true}`. A scene reads the tracker through
`self._mxbiflow.mxbi.eyetracker`, which is `None` when none is configured. The mx-eye
tracker is the private `mxbiflow-mx-eye` package: an experiment that uses it depends on it.

## Data flow

```
Backend reader thread (mx-eye plugin)     Game.play() frame (60 Hz)
  MxEye.read(timeout=poll_timeout)   ┌─ pygame events  → scene_manager.handle_event
  → keep the latest fresh sample     ├─ scene_manager.update(dt) → Scene.update(dt_s)
                                     ├─ aplayer.update / scheduler.update
                                     ├─ mxbiflow.update()          (FrameTimer only)
                                     └─ draw → apply_pending
```

The reader thread stores the latest sample, `sample()` drops anything older
than `max_age_ms`, and the game loop simply asks for the current value when it
needs it. Gaze is a continuous "latest value" signal, so it is consumed by
pulling rather than by posting a pygame event per sample: a 60–100 Hz stream
turned into events would flood the event queue, while sparse device events
(see `DetectorBridge`) exist for state transitions.

The mx-eye SDK subscribes asynchronously, so starting before the tracker
publishes is not an error: gaze simply stays `None` until samples arrive. The
SDK has no compatibility layer, so the `mxbiflow-mx-eye` plugin pins
`py-mx-eye` to the SDK contract its driver consumes.

## Plugins

A plugin package exposes one `EyetrackerPlugin` in the `mxbiflow.eyetrackers`
entry point group:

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

The model subclasses `EyetrackerConfig` (`type`, `id`, `enabled`) and its
`type` default is the name the hardware configuration uses; `create` builds an
`Eyetracker` from one configuration. When the hardware model is imported,
mxbiflow loads every installed plugin and validates the `eyetrackers` list
against their models. It fails loudly when an entry point is not an
`EyetrackerPlugin`, when two plugins claim one `type`, and when a configuration
names a `type` no installed plugin provides. The JSON Schema of the hardware
configuration therefore lists the trackers of the installed plugins.

## Consuming gaze per frame

Scenes read `MXBIFlow.eye_sample` from `update(dt_s)`. The value is `None`
whenever there is no usable gaze for that frame:

| Situation | `eye_sample` |
| --- | --- |
| No `eyetracker` configured (or `enabled: false`) | `None` |
| Tracker running, pupil detected | The latest `EyeSample` |
| No sample yet | `None` |
| Tracker configured but not publishing (offline, or acquisition stopped) | `None` |
| Latest sample older than `max_age_ms` | `None` |
| Sample stream stopped or tracker unreachable | `None` |
| Pupil not detected in the frame (NaN coordinates) | `None` |

A scene that needs gaze reads it from its `MXBIFlow` and resets its own
accumulators whenever the sample is missing:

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

Give a helper called from `update` the sample as an argument.

## Coordinates

`EyeSample.x`/`y` carry the gaze output supplied in the mx-eye SDK frame's
`x`/`y` fields. The frame's separate `pupil_x`/`pupil_y` and `cr_x`/`cr_y`
fields remain raw diagnostic measurements and are not substituted into the
behavioral gaze signal. When mx-eye applies a screen calibration, scenes
therefore receive the calibrated screen coordinates without calibration logic
inside mxbiflow.

## Not supported yet

- **Per-frame snapshot.** `eye_sample` is read live, so a sample that arrives
  between `update()` and `draw()` can be seen as a slightly newer value by
  `draw()`. If strict intra-frame consistency is ever required, `MXBIFlow`
  would sample once per frame in `MXBIFlow.update()` and cache it, and
  `Game.play()` would have to call `mxbiflow.update()` before
  `scene_manager.update(dt)` instead of after it (otherwise scenes would read
  the previous frame's value). Scenes would not change.
- **Fixation / dwell detection.** Accumulating time, hit-testing and reward
  decisions stay in the experiment's scenes.
- **Gaze logging.** Samples are not persisted to the session data yet.
