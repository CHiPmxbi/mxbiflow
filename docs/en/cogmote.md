# Data exchanged with cogmote

The deployed entry reads `--request` once for configuration and optional launch context. Hardware always comes from the device. See [Configuration](configuration.md). The experiment validates stage parameters and animal progress.

**Rig panels.** Set `COGMOTE_URL` to the controller origin, `COGMOTE_CLIENT_ID`
to its registered public client and `COGMOTE_DEVICE_CODE` to the inventory code.
The SDK uses Device Flow and calls `GET /api/devices/{code}/config` and
`PUT /api/devices/{code}/operator/config`. Saves include the revision and complete configuration. The server rejects stale revisions and active runs.
The picker retains configured animals and requests up to 50 additional matches
through `GET /api/subjects` with personal delegation. Each needs a name and
exactly one `rfid` tag.

## While a run plays

Opening Cogmote publishes running status and PID. A network outage produces a warning. Explicit refusal prevents startup. Readiness is signalled to systemd after initialization.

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

**Write-back** After normal completion, local `PUT /run/config` carries the original configuration_id and revision and the complete configuration with updated per-animal progress. The controller checks roster, identity and authorization. Without write-back context, on abort or on crash there is no write-back. Finalization removes trials and trials.schema. The next run clears run-summary at startup.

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
