# Local run

`uv run main.py`, not signed in, opens the wizard: the MXBI panel edits the
hardware, the experiment panel the session. A local run needs no cogmoteGO, cogmote or
CogMatrix, for developing and testing an experiment on your own machine.

The panels start from the last run on this rig, also when cogmote started it:
`game.play()` saves every run's configuration in `config/run.json` when it starts, and
again after the run with the animals' progress. `cogsoma_config` is not part of it, so a local
run never uploads or reports. The other way does not exist: cogmote does not learn of a
local run, and its next run overwrites the file, with the progress cogmote knows.

| What | Where |
| --- | --- |
| Configuration: session and hardware | `<experiment>/config/run.json` |
| Experimenters and animals | `~/.config/mxbi/db.json` |
| Wizard settings | `<experiment>/config/mxbi_panel.json` |
| Frequency response table | `~/.config/mxbi/frequency_response_table.json` |

`db.json` lists the experimenters and maps each RFID tag to an animal's name;
the experiment panel saves only animals listed there. It is the rig's copy of the
animals in CogMatrix, for when that is out of reach. A run from cogmote adds its
animals and experimenter, and the panels add the animals CogMatrix offers to a
signed-in operator. CogMatrix wins: an animal replaces those with its name or its
tag. Nothing is removed, so an animal deleted in CogMatrix stays until you delete it. An animal has exactly one
RFID tag: a name under more than one tag refuses the run.

```json
{ "experimenter": ["me"], "animals": { "0001": "Mira", "0002": "Kiwi" } }
```

The run makes no request to cogmoteGO: no status, trials, summary, command
proxy, CogMatrix session or upload, camera recording or report. Only a crash is sent, when
`main` opens `CrashReports`, and the rig then waits until a person
[stops the run](main.md#after-a-failure).
Any of these files that exists but is invalid is logged and the process exits; nothing replaces an invalid file with
defaults. Fix or delete it. Trial data still goes to `<experiment>/data` and the run end window
shows the summary.
