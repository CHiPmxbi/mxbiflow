# Data exchanged with cogmote

This page lists everything an mxbiflow experiment and cogmote send each other, and the
rules both sides keep. The code is in `mxbiflow.cogsoma.cogmote` and its neighbours
(`dto`, `manifest`, `rig`, `failures`).

## Who decides what is sent?

The experiment's `main`. mxbiflow's core knows nothing of cogmote: a local run sends
nothing but a crash report, with `CrashReports`. `main` adds cogmote by opening it, and each call it makes is one part of the
exchange:

| Call in `main` | What cogmote gets |
|:--|:--|
| `@report_failures` | a refused start, as a notification |
| `print_manifest(scene_manager)` | the manifest, when the deploy runs `main.py --manifest` |
| `load_config(scene_manager, flags.config)` | reads the run configuration; without a file, the rig panels can edit the configuration in cogmote |
| `with Cogmote(game, config.cogsoma_config.cogmote, progress) as cogmote` | the device status while the run plays, each trial, the commands; when the block ends, idle or failed, and a crash report after a crash |
| `cogmote.started()` | nothing: it tells systemd that the run started |
| `cogmote.finishing()` | the run summary and, from then on, the steps after the run in `progress` |
| `cogmote.finish()` | the run's updated session, the session report |
| `with FinishWindow(game, progress)` | nothing: it shows the same steps on the rig's own screen |

A configuration from cogmote is run with `Cogmote`. The other services (`CogMatrix`,
`Camera`) are opened in the same `with` statement, take the same `progress` and are finished
in `main` the same way; they are not part of this page.

## How does data travel?

Always through the device's own cogmoteGO, on loopback, with pymoteGO. mxbiflow never
calls the cogmote API. cogmoteGO passes most bodies on unread; where it checks one, the
check is noted below.

| Data | Direction | Path in cogmoteGO | Model in mxbiflow | Model in cogmote |
|:--|:--|:--|:--|:--|
| Manifest | rig → cogmote | written by the deploy, pushed by `POST /api/sync` | `ExperimentManifest` | `experiments/framework.ts` |
| Run configuration | cogmote → rig | file named by `--config` | `RemoteSessionConfig` | `mxbi/run-configuration.ts` |
| Operator configuration | both | `GET`/`PUT /operator/config` | `RemoteSessionConfig` | `http/operator-config.ts` |
| Operator | both | `POST /operator/sign-in`, `GET`/`DELETE /operator` | pymoteGO `Operator` | |
| Device status | rig → cogmote | `PATCH /status` | pymoteGO `StatusPatch`, `Step` | `lib/devices.ts` `TaskStatus` |
| Trials | rig → cogmote | broadcast `trials` | `TrialEvent` | `lib/trial-overlay.ts` |
| Table hint | rig → cogmote | broadcast `trials.schema` | `SchemaHint` | `lib/record-columns.ts` |
| Run summary | rig → cogmote | broadcast `run-summary` | `SessionSummary` | `lib/run-end.ts` |
| Commands | cogmote → rig | command proxy `mxbiflow` | `RemoteCommand` | rendered from the schema |
| Updated session | rig → cogmote | `PUT /run/config` | `SessionConfig`, sent with pymoteGO `Run` | `http/run-session.ts` |
| Session report | rig → cogmote | `POST /reports` | pymoteGO report blocks | report page |
| Notifications | rig → cogmote | `POST /notifications` | plain text | |

## Before a run

**Manifest.** The deploy runs `main.py --manifest`, which prints `ExperimentManifest` as
JSON (dumped `by_alias`, so a stage's schema is `schema`). `manifest_version` is 6. It
holds the JSON Schemas of `session`, `hardware` and `cogsoma_config`, and per stage its
name, title, description, level IDs (none for a stage without levels), schema and `template`. cogmote refuses a version it
does not support. Markers in the schemas tell cogmote's editor which picker to show:
`x-cogmatrix` (a CogMatrix record: `protocol`, `repository`, `subject`), `x-mxbi-stage`,
`x-mxbi-subject`; `readOnly` fields are filled in by cogmote.

**Run configuration.** cogmote composes it, cogmoteGO writes it to a file for one run,
and `main` reads it with `load_config`:

```json
{
  "experiment_config": { "session": {}, "hardware": {} },
  "cogsoma_config": {
    "cogmote": { "configuration_id": "", "revision": "", "device_name": "", "send_report": false },
    "cogmatrix": { "url": "", "operator": {}, "protocol": {}, "repository": {} },
    "camera": { "capture_latency_ms": 0 }
  }
}
```

`experiment_config` is the same `Configuration` a local run reads. Unknown fields are
refused. A configuration the experiment cannot run is refused at the start, not when
cogmote saves it: the experiment is the only place that decides.

**Rig panels.** Started by hand, without `--config`, `main` shows the panels. When the
operator signs in with CogID through cogmoteGO, the panels load the device's
configuration with `GET /operator/config` and save it with `PUT /operator/config {revision, session, hardware}`;
signed out, they edit the experiment's own files. A save with an old `revision` is refused with
`revision_stale`; one while a run is active with `run_active`. The panels offer the
configuration's subjects and, when the configuration names CogMatrix, the subjects
CogMatrix lists for the device (`DeviceAPI.list_subjects()`, with the token from
cogmoteGO): those with a name and exactly one identifier of the scheme `rfid`.

## While a run plays

**Start.** Opening `Cogmote` clears the last run's trials and summary and patches the
status to `running` with `pid`, `session_id` (mxbiflow's session number, as a string),
`started_at` and no steps. When cogmoteGO refuses or cannot be reached, the run is
refused. Right before the game loop starts, `cogmote.started()` tells systemd `READY=1`;
a refused start tells it `STATUS=<reason>` and exits with 1, which cogmote shows as the
reason.

**Each trial.** A scene calls `self._mxbiflow.publish_trial(record, correct=...)`, which
patches the status with `subject` and `task` (`<stage>@<level>`, or `<stage>` without levels) and publishes one event
to `trials`:

```json
{
  "trial_id": 7, "animal": "Mira", "stage": "detect", "level": 1, "correct": true,
  "level_trial_id": 3, "animal_session_id": 1, "animal_session_trial_id": 4,
  "session_id": 0,
  "record": { "response_latency_ms": 512.5 }
}
```

`level` and `level_trial_id` are `null` in a stage without levels. `record` is the
experiment's record without its `AnimalBaseInfo`, whose fields are the top level. Whenever the record model changes, `trials.schema` gets a new hint:

```json
{
  "version": 1,
  "columns": ["trial_id", "animal", "stage", "level", "correct", "record.response_latency_ms"],
  "fields": { "record.response_latency_ms": { "title": "Reaction time", "unit": "ms" } },
  "expanded": ["record"]
}
```

Fields are named by their dotted path. A column comes from `COLUMN` in a field's
`json_schema_extra`, a title from the field's `title`, `unit` and `decimals` from
`json_schema_extra`. An object not in `expanded` starts collapsed.

Trial requests run on a background thread: a slow or absent cogmoteGO never stops the
game loop, and failures are logged.

**Commands.** The game loop registers the command proxy `mxbiflow` with a description of
every command: name, title, description, JSON Schema of its params, whether to confirm,
whether it is the graceful stop. cogmoteGO checks the params against the schema; the
reply is `{ok, message, data}`. See [remote-control.md](remote-control.md).

## After a run

**Run summary.** At `cogmote.finishing()`, after the game loop quit, `run-summary` gets
one `SessionSummary`: the
session number, duration, and per animal its trials, accuracy and stage levels.

**Steps.** The status shows `state: finishing` with the steps after the run, each
`{name, label, state, done, total, unit, reason, url}`; `state` is `waiting`, `running`,
`done` or `failed`, and `unit` is `bytes` for uploads. Steps come from every service
`main` finishes, in its order. When the `with` block of `Cogmote` ends, the state becomes
`failed` if a step failed, else `idle`. The steps stay until the next run starts.

**Updated session.** `cogmote.finish()` sends the run's whole `session` back, with each
subject's `config` where its next run starts:
`PUT /run/config {configuration_id, revision, session}`, the first two from
`cogsoma_config.cogmote` of the run file. cogmoteGO passes `session` on unread; only
cogmote reads it. cogmote refuses with 409 when the configuration is no longer the
device's current one, or (`revision_stale`) when it changed since the run started, which
the lock on a configuration in use should prevent. `hardware` is not sent: a run does
not change the device's preset. Only a run that ended normally writes back.

**Session report.** With `send_report`, `cogmote.finish()` sends the report: the
session's figures, a table of the animals and the session details, the same for every
experiment. cogmote answers with a link, shown in the report step, and emails the report
to the device's subscribers. Analysis belongs in the CogMatrix analysis pipelines, not in
the report.

**Failures.** When the `with` block of `Cogmote` ends with an error, a crash report
(plain text with the log tail, cut to 10 KB) goes to `POST /notifications`, unless the
run was refused, and the status shows `failed` with a failed `run` step. Nothing is
written back. `@report_failures` sends a notification that a run cogmote started was
refused.

## Rules both sides keep

- **An absent value is absent or `null`, never `""`.** Optional fields such as
  `default_scene`, `fault_fallback` and `unknown_animal_as` are left out when not chosen.
- **CogMatrix IDs are UUIDs.** Subjects, protocols and repositories are referred to by
  `{id, name}`; `id` must be a UUID, and a configuration with any other `id` is invalid.
- **Every field sent has a reader.** A field nobody reads is removed on both sides, not
  sent "for later".
- **A run starts clean.** It clears the last run's trials, summary and steps; nothing is
  retried from an earlier run.
- **Nothing a run sends during play can stop it.** Only the start needs cogmoteGO; later
  requests are logged when they fail.
- **Format changes go to both sides together.** There is no fallback for an older
  format: mxbiflow, the experiments and cogmote are deployed together.
