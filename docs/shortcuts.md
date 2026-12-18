# Keyboard Shortcuts

This document lists the keyboard shortcuts supported by the MXBI game loop.
They are all in `handle_key` in `src/mxbiflow/gameloop/shortcuts.py`, which calls the
operator's actions in `controls.py`.

| Key | Action | Notes |
| --- | --- | --- |
| `Esc` | Quit the game | Stops the game loop and cleans up the session. |
| `q` | Quit the game | Same as `Esc`. |
| `c` | Capture a screenshot | Saved to the session screenshot directory. |
| `0` – `5` | Simulate the RFID animal at the corresponding index entering | Index follows the configured animal map order; only effective with a mock detector. |
| `l` | Simulate the current animal leaving | Only effective with a mock detector. |
| `[` | Level down | Lowers the current animal's level in its stage, down to level 1. Does nothing in a stage without levels. |
| `]` | Level up | Raises the current animal's level in its stage, up to the stage's last level. Does nothing in a stage without levels. |
| `,` | Previous stage | Moves to the previous stage in the session's `stage_order` list. |
| `.` | Next stage | Moves to the next stage in the session's `stage_order` list. |

An action that cannot be done, for example without an animal at the device, changes
nothing and logs why.

The same actions are available remotely through cogmoteGO; see
[remote-control.md](remote-control.md).

## Adding a new shortcut

1. Add a `case` for the key in `handle_key`.
2. Document the key in the table above.
3. Add the key to the test in `tests/test_shortcuts.py`.
