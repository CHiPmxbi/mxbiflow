# Local run

`uv run main.py`, not signed in, opens the wizard: the MXBI panel edits the
hardware, the experiment panel the session. A local run needs no cogmoteGO, cogmote or
CogMatrix, for developing and testing an experiment on your own machine.

Acceptance saves configuration, and normal completion saves updated progress. Refusal preserves the accepted copy. Restoring keeps the switches and discards the transient context. CogMatrix recording requires a new request and grant.

| What | Where |
| --- | --- |
| Experiment parameters | `<experiment>/config/configuration.json` |
| Rig hardware | `~/.config/mxbi/hardware.json` |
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

Local runs default to no service calls. Enabling recording or reports requires the corresponding local service.
