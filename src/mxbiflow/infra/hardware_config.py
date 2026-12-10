"""The rig hardware configuration of a run (#210, #286).

A run from cogmote takes cogmote's current hardware preset, which cogmoteGO
caches under the ``hardware`` key of the device configuration
(cagelab/cogmote#439), and never reads or writes a local file. A local run
reads the experiment's own ``config/mxbi.json``, which the wizard's MXBI panel
edits.
"""

from collections.abc import Mapping

from pydantic import ValidationError

from ..core.path import get_mxbi_config_path
from ..driver import MXBIModel
from ..driver.audioplayer.frequency_response_table import FrequencyResponseTable
from .cogmote_config import CogmoteConfigError


class HardwareConfigError(CogmoteConfigError):
    """No usable hardware configuration; the message says why."""


def cogmote_hardware_config(config: Mapping[str, object]) -> MXBIModel:
    """Return the hardware preset of the cogmote device configuration.

    Raises :class:`HardwareConfigError` when the device has no preset or
    mxbiflow cannot read it.
    """
    hardware = config.get("hardware")
    if hardware is None:
        raise HardwareConfigError(
            "no hardware preset: choose one for this device in cogmote"
        )
    try:
        return MXBIModel.model_validate(hardware)
    except ValidationError as error:
        raise HardwareConfigError(
            f"the hardware preset in cogmote is invalid: {error}"
        ) from error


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


def cogmote_device_name(config: Mapping[str, object]) -> str:
    """Return the device name in cogmote.

    Raises :class:`~mxbiflow.infra.cogmote_config.CogmoteConfigError` without one.
    """
    device = config.get("device")
    name = device.get("name") if isinstance(device, dict) else None
    if isinstance(name, str) and name:
        return name
    raise CogmoteConfigError("the device has no name in cogmote")
