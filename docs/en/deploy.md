# Deploying an experiment

Provide a valid working directory and executable entry. Forward the single-use file from cogmoteGO to `uv run --locked main.py --config <path>`. Discovery lists the experiment name and nullable commit. Prepare hardware separately.

The experiment entry point handles managed startup. When both `COGMOTE_MANAGED=1` and `NOTIFY_SOCKET` are present, call the device SDK to accept or reject once. Keep hardware configuration on the rig.
