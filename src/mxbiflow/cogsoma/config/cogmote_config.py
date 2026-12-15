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
from ...models.animal import AnimalConfig
from ...models.session import SessionConfig
from ...models.stage_config import DEFAULT_KEY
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


def session_config_from_experiment(
    experiment: ExperimentConfig, *, stages: Sequence[str]
) -> SessionConfig:
    """Map the cogmote configuration to the session configuration of a run.

    Each subject starts from its configuration as cogmote sent it (#307):
    its stage, level and own defaults; nothing is merged from local files.
    ``stages`` are the stages the experiment registers, in order. Raises
    :class:`CogmoteConfigError` for stages the experiment does not register,
    entries other than the default in a stage configuration, a fallback animal
    the configuration does not have, and a subject without exactly one RFID
    tag: an MXBI animal carries one (#300), though CogMatrix allows several.
    """
    for subject in experiment.subjects:
        if len(subject.rfid_tags) != 1:
            raise CogmoteConfigError(
                f"{subject.name or subject.id} must have exactly one RFID tag, "
                f"has {len(subject.rfid_tags)}: {', '.join(subject.rfid_tags)}"
            )
    names = [animal.name for animal in experiment.subjects]
    if len(set(names)) != len(names):
        raise CogmoteConfigError(f"animal names must be unique: {', '.join(names)}")
    parameters = experiment.parameters
    if parameters.unknown_animal_as not in names:
        raise CogmoteConfigError(
            f"unknown_animal_as {parameters.unknown_animal_as!r} is not one of the "
            f"configured animals: {', '.join(names)}"
        )
    for stage, document in experiment.stages.items():
        extra = sorted(set(document) - {DEFAULT_KEY})
        if extra:
            raise CogmoteConfigError(
                f"the configuration of stage {stage} has entries {', '.join(extra)}; "
                "a subject's own defaults belong in its configuration"
            )
    unknown = sorted(
        {subject.config.stage for subject in experiment.subjects}.union(
            s for s in (parameters.default_scene, parameters.fault_fallback) if s
        )
        .union(experiment.stages)
        .union(
            stage for subject in experiment.subjects for stage in subject.config.stages
        )
        .difference(stages)
    )
    if unknown:
        raise CogmoteConfigError(
            f"unknown stages {', '.join(unknown)}; "
            f"this experiment registers {', '.join(sorted(stages))}"
        )

    def animal_config(subject: ExperimentSubject) -> AnimalConfig:
        return AnimalConfig(
            rfid_tag=subject.rfid_tags[0],
            name=subject.name,
            stage=subject.config.stage,
            level=subject.config.level,
            stages=subject.config.stages,
        )

    return SessionConfig(
        reward_type=parameters.reward_type,
        send_email=parameters.send_email,
        note=parameters.note,
        default_scene=parameters.default_scene,
        unknown_animal_as=parameters.unknown_animal_as,
        fault_fallback=parameters.fault_fallback,
        hide_cursor=parameters.hide_cursor,
        fullscreen=parameters.fullscreen,
        animals=tuple(animal_config(subject) for subject in experiment.subjects),
        record_camera=experiment.recording.record_camera,
        capture_latency_ms=experiment.recording.capture_latency_ms,
        stage_configs=experiment.stages,
    )
