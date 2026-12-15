"""Between cogmote's experiment configuration and the core's session configuration (#336).

:class:`~mxbiflow.cogsoma.dto.cogmote.ExperimentConfig` is what cogmote sends and
:class:`~mxbiflow.models.session.SessionConfig` is what every run starts from; the
core does not know cogmote. This module is the only place that converts one to the
other, so a setting added to both is added here, in both directions.
"""

from collections.abc import Mapping, Sequence

from ...models.animal import AnimalConfig
from ...models.session import SessionConfig
from ...models.stage_config import DEFAULT_KEY
from ..dto.cogmote import (
    ExperimentConfig,
    ExperimentParameters,
    ExperimentSubject,
    SubjectConfig,
)
from .cogmote_config import CogmoteConfigError


def session_config_from_experiment(
    experiment: ExperimentConfig, *, experimenter: str, stages: Sequence[str]
) -> SessionConfig:
    """Map the cogmote configuration to the session configuration of a run.

    Each subject starts from its configuration as cogmote sent it (#307):
    its stage, level and own defaults; nothing is merged from local files.
    ``experimenter`` is the person cogmote names as operator, which the
    experiment does not carry. ``stages`` are the stages the experiment
    registers, in order. Raises :class:`CogmoteConfigError` for stages the
    experiment does not register, entries other than the default in a stage
    configuration, a fallback animal the configuration does not have, and a
    subject without exactly one RFID tag: an MXBI animal carries one (#300),
    though CogMatrix allows several.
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
        experimenter=experimenter,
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


def experiment_from_session_config(
    config: SessionConfig,
    *,
    experiment: ExperimentConfig,
    subject_ids: Mapping[str, str],
) -> ExperimentConfig:
    """Return ``experiment`` with the parameters and the animals of ``config``.

    The rig panels edit only those: the protocol, the repository, the recording and
    the stage configurations stay as in ``experiment``, the configuration the panels
    loaded. ``subject_ids`` has the CogMatrix subject ID of every animal of
    ``config``, by name. The experimenter is left out: cogmote takes whoever saves.
    """

    def subject(animal: AnimalConfig) -> ExperimentSubject:
        return ExperimentSubject(
            id=subject_ids[animal.name],
            name=animal.name,
            rfid_tags=(animal.rfid_tag,),
            config=SubjectConfig(
                stage=animal.stage, level=animal.level, stages=animal.stages
            ),
        )

    return experiment.model_copy(
        update={
            "parameters": ExperimentParameters(
                reward_type=config.reward_type,
                default_scene=config.default_scene,
                fault_fallback=config.fault_fallback,
                unknown_animal_as=config.unknown_animal_as,
                fullscreen=config.fullscreen,
                hide_cursor=config.hide_cursor,
                send_email=config.send_email,
                note=config.note,
            ),
            "subjects": tuple(subject(animal) for animal in config.animals),
        }
    )
