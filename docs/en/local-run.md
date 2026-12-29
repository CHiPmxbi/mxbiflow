# Local run

`uv run main.py`, not signed in, opens the wizard: the MXBI panel edits the
hardware, the experiment panel the session. A local run needs no cogmoteGO, cogmote or
CogMatrix, for developing and testing an experiment on your own machine.

Normal completion atomically replaces the specified file with updated progress. Refusal or a crash during play leaves the input file intact.

| What | Where |
| --- | --- |
| Experiment parameters | `<experiment>/config/configuration.json` |
| Rig hardware | `~/.config/mxbi/hardware.json` |
| Experimenters and animals | `~/.config/mxbi/db.json` |
| Wizard settings | `<experiment>/config/mxbi_panel.json` |
| Frequency response table | `~/.config/mxbi/frequency_response_table.json` |

The local database lists experimenters and animals by RFID tag.

```json
{ "experimenter": ["me"], "animals": { "0001": "Mira", "0002": "Kiwi" } }
```
