"""The rig hardware configuration of a run from cogmote (#210, #286).

A run from cogmote takes cogmote's current hardware preset, which cogmoteGO
caches under the ``hardware`` key of the device configuration
(cagelab/cogmote#439), and never reads or writes a local file. A local run
reads the experiment's own file instead
(:mod:`mxbiflow.infra.hardware_config`).
"""

from collections.abc import Mapping

from pydantic import ValidationError

from ...driver import MXBIModel
from ...infra.hardware_config import HardwareConfigError
from .cogmote_config import CogmoteConfigError


def cogmote_hardware_config(config: Mapping[str, object]) -> MXBIModel:
    """Return the hardware preset of the cogmote device configuration.

    Raises :class:`~mxbiflow.infra.hardware_config.HardwareConfigError` when
    the device has no preset or mxbiflow cannot read it.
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


def cogmote_device_name(config: Mapping[str, object]) -> str:
    """Return the device name in cogmote.

    Raises :class:`~mxbiflow.cogsoma.config.cogmote_config.CogmoteConfigError` without one.
    """
    device = config.get("device")
    name = device.get("name") if isinstance(device, dict) else None
    if isinstance(name, str) and name:
        return name
    raise CogmoteConfigError("the device has no name in cogmote")
