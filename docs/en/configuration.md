# Configuration

mxbiflow takes one configuration, complete enough to run the experiment once
(`mxbiflow.core.configuration.Configuration`).

```json
{
  "session": {
    "experimenter": "Ada",
    "subjects": [
      {
        "name": "Mira",
        "rfid_tag": "0001",
        "config": {"stage": "final", "progress": {"level": 1}, "stages": {"final": {"p1": 0.4}}}
      }
    ],
    "unknown_animal_as": "Mira",
    "stage_configs": {}
  },
  "hardware": {
    "rewarders": [{"type": "mock", "enabled": true}],
    "detectors": [{"type": "mock", "enabled": true}]
  }
}
```

- `session` is `SessionConfig` (`mxbiflow.models.session_config`): the subjects, the
  settings of the run, such as `max_fps` (30 by default), and in `stage_configs` the configuration of each stage that
  doesn't use the default of its `config.json`. A subject's `id` is its CogMatrix
  ID, which mxbiflow itself does not read.
- `hardware` is `MXBIModel` (`mxbiflow.driver`).

cogmote sends a `RemoteSessionConfig` (`mxbiflow.cogsoma`): this configuration as
`experiment_config`, and `cogsoma_config` for the services. `python -m mxbiflow.cogsoma schema`
prints its JSON Schema. A file without `cogsoma_config` is a local run; there is no other switch.

```json
{
  "experiment_config": {"session": {}, "hardware": {}},
  "cogsoma_config": {
    "cogmote": {"configuration_id": "…", "revision": "…", "device_name": "rig-3", "send_report": false},
    "cogmatrix": {
      "url": "https://matrix.example/api/graphql",
      "operator": {"issuer": "…", "subject": "…"},
      "protocol": {"id": "…", "name": "…"},
      "repository": {"id": "…", "name": "…"}
    },
    "camera": {"capture_latency_ms": 40}
  }
}
```

Each part of `cogsoma_config` is for the object of the same name in `main`. `camera` is `null` to not
record. `CogMatrix` needs every subject's ID and all four of its fields, and refuses the run otherwise. cogmote fills in the fields that
are `readOnly` in the schema, the operator the others.

mxbiflow checks all of it before the run starts, and a run that doesn't fit does not
start: every registered stage's configuration, each subject's own defaults merged over
it, that each subject's progress fits its stage, every stage name, and unknown
fields, which are refused and not ignored.

In cogmote, operators edit the same configuration. The fields with a marker get a
picker and all others are JSON: `x-mxbi-stage` names a registered stage,
`x-mxbi-subject` one of the configuration's subjects, and `x-cogmatrix` a CogMatrix
record.

## Subjects

Each subject has its name, exactly one RFID tag and its configuration.

`stage` and `progress` are where the subject's next run starts: `progress` is
`{"level": 2}` in a stage with levels and `null` in one without. `stages` maps a
stage name to the fields of that stage's configuration that differ for this
subject, its own defaults. CogMatrix keeps none of it.

A run never queries CogMatrix for animals: it takes the subjects of its
configuration.

RFID isn't reliable, and every animal at the device gets a task: a failed read
and a tag of no configured animal both run as `unknown_animal_as`, a required
parameter that names one of the configured animals. Trials during the fallback
are recorded under that animal and `rfid.log` keeps the reads. When a later read
gives a configured animal, the run moves to it at the end of the running trial.

A run from cogmote is one session: it takes the configuration once, from the
`--config` file or from the panels' last save. It never asks cogmoteGO for the
configuration afterwards, and never merges it with a local file or falls back to one. When the run cannot start, it sends the reason as a critical
notification and exits with status 1. Each run clears the `trials` broadcast first,
so the cogmote views do not replay the previous run.

## Hardware configuration

The rig hardware (screen size, rewarders, detectors, eye trackers; the
`MXBIModel` in `mxbiflow.driver`) belongs to the device, not to an experiment.
cogmote keeps named hardware presets per device and sends the current one as
`hardware`. In a local run it is in `config/run.json`, which the wizard's device
panel edits. The device name in cogmote names the rig in report and CogMatrix
session titles.

The speaker's frequency response table is part of it: `frequency_response_table`
maps a tone frequency to a master volume, entered as a table in the preset, and
stages read it from `mxbi.aplayer.frequency_response_table`. Without a table that
is `None`, and tones play at the volume of their unit. The panels of a
local run take the table from `~/.config/mxbi/frequency_response_table.json` when that
file exists.
