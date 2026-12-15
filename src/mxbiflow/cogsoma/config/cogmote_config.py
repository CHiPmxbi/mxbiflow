"""The device configuration that cogmote composes for a run (#334).

A run starts from one complete object: the file cogmoteGO writes before it
starts the experiment, or cogmote's answer to the panels' last save. Its
``experiment`` key holds :class:`~mxbiflow.cogsoma.dto.cogmote.ExperimentConfig`
with the configuration's subjects, each with its RFID tag and its configuration
(cagelab/cogmote#344, #615). The rig never queries CogMatrix for them.
"""

from collections.abc import Mapping, Sequence
from pathlib import Path

from pydantic import JsonValue, TypeAdapter, ValidationError

from ...errors import RunRefused
from ..dto.cogmote import ExperimentConfig, ExperimentSubject

type DeviceConfig = dict[str, JsonValue]
"""The complete configuration of one device, as cogmote composed it."""

_DEVICE_CONFIG: TypeAdapter[DeviceConfig] = TypeAdapter(dict[str, JsonValue])


class CogmoteConfigError(RunRefused):
    """The cogmote configuration cannot start a run; the message says why."""


def subject_ids(subjects: Sequence[ExperimentSubject]) -> dict[str, str]:
    """Each subject's CogMatrix ID, by its name, the animal's name in the run."""
    return {subject.name: subject.id for subject in subjects}


def read_device_config(path: Path) -> DeviceConfig:
    """Return the device configuration in the file ``path``.

    Raises :class:`CogmoteConfigError` when there is none or it is not a JSON
    object.
    """
    try:
        return _DEVICE_CONFIG.validate_json(path.read_bytes())
    except OSError as error:
        raise CogmoteConfigError(
            f"cannot read the configuration file {path}: {error.strerror}"
        ) from error
    except ValidationError as error:
        raise CogmoteConfigError(
            f"the configuration file {path} is invalid: {error}"
        ) from error


def cogmote_operator_name(config: Mapping[str, object]) -> str | None:
    """The name of the device configuration's operator, who last saved it; ``None`` without one."""
    operator = config.get("operator")
    name = operator.get("name") if isinstance(operator, Mapping) else None
    return name if isinstance(name, str) and name else None


def experiment_config(config: Mapping[str, object]) -> ExperimentConfig:
    """Return the experiment of the device configuration.

    Raises :class:`CogmoteConfigError` when none is configured or mxbiflow
    cannot read it.
    """
    experiment = config.get("experiment")
    if experiment is None:
        raise CogmoteConfigError(
            "no experiment is configured for this device in cogmote"
        )
    try:
        return ExperimentConfig.model_validate(experiment)
    except ValidationError as error:
        raise CogmoteConfigError(
            f"the experiment in cogmote is invalid: {error}"
        ) from error


def configuration_id(config: Mapping[str, object]) -> str:
    """The ID of the configuration in cogmote that the device configuration carries.

    A completed run writes the subjects' configurations back to it. Raises
    :class:`CogmoteConfigError` without one.
    """
    configuration = config.get("configuration")
    id = configuration.get("id") if isinstance(configuration, Mapping) else None
    if not isinstance(id, str) or not id:
        raise CogmoteConfigError("the cogmote configuration names no configuration ID")
    return id
