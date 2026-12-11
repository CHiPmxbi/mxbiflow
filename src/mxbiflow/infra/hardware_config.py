"""The rig hardware configuration of a local run (#210, #286).

A local run reads the experiment's own ``config/mxbi.json``, which the
wizard's MXBI panel edits. A run from cogmote takes cogmote's hardware preset
instead (:mod:`mxbiflow.cogsoma.hardware_config`).
"""

from pydantic import ValidationError

from ..cogsoma.cogmote_config import CogmoteConfigError
from ..core.path import get_mxbi_config_path
from ..driver import MXBIModel
from ..driver.audioplayer.frequency_response_table import FrequencyResponseTable


class HardwareConfigError(CogmoteConfigError):
    """No usable hardware configuration; the message says why."""


def local_hardware_config() -> MXBIModel:
    """Return the experiment's own hardware configuration, for a local run.

    Raises :class:`HardwareConfigError` when there is none or it is invalid.
    """
    path = get_mxbi_config_path()
    try:
        text = path.read_text(encoding="utf-8")
    except FileNotFoundError as error:
        raise HardwareConfigError(
            f"no hardware configuration: configure the rig in the MXBI panel ({path})"
        ) from error
    try:
        config = MXBIModel.model_validate_json(text)
    except ValidationError as error:
        raise HardwareConfigError(
            f"the hardware configuration {path} is invalid: {error}"
        ) from error
    # The table comes from its own file, shared by the experiments.
    try:
        table = FrequencyResponseTable.from_file()
    except ValidationError as error:
        raise HardwareConfigError(
            f"the frequency response table is invalid: {error}"
        ) from error
    config.frequency_response_table = table.root if table else {}
    return config
