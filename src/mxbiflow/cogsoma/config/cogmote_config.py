"""The experiment configuration that cogmote sends to the rig.

cogmoteGO caches the device configuration from its heartbeat; the
``experiment`` key holds :class:`~mxbiflow.cogsoma.dto.cogmote.ExperimentConfig`
with the subjects enrolled on the device in CogMatrix, each with its RFID tag,
settings and current progress (cagelab/cogmote#344, #611). The rig never
queries CogMatrix for them.
"""

from collections.abc import Mapping, Sequence

from pydantic import ValidationError
from pymotego import Client

from ...models.animal import AnimalConfig
from ...models.progress import Progress
from ...models.session import SessionConfig
from ...models.stage_config import DEFAULT_KEY
from ...scene.idle.idle import IDLE
from ..dto.cogmote import ExperimentConfig, ExperimentSubject


class CogmoteConfigError(Exception):
    """The cogmote configuration cannot start a run; the message says why."""


def subject_ids(subjects: Sequence[ExperimentSubject]) -> dict[str, str]:
    """Each subject's CogMatrix ID, by its name, the animal's name in the run."""
    return {subject.name: subject.id for subject in subjects}


def tracks_progress(subjects: Sequence[ExperimentSubject]) -> bool:
    """The protocol tracks progress: every subject has some (#285)."""
    return bool(subjects) and all(s.progress is not None for s in subjects)


def read_cogmote_config(client: Client | None = None) -> Mapping[str, object]:
    """Return the device configuration that cogmoteGO caches.

    Raises :class:`CogmoteConfigError` when cogmoteGO is unreachable.
    """
    try:
        return (client if client is not None else Client()).get_config()
    except Exception as error:
        raise CogmoteConfigError(
            f"cannot read the cogmote configuration: {error}"
        ) from error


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


def session_config_from_experiment(
    experiment: ExperimentConfig,
    *,
    stages: Sequence[str],
    progress_model: type[Progress] = Progress,
) -> SessionConfig:
    """Map the cogmote configuration to the session configuration of a run.

    Each subject starts from its progress and settings as cogmote sent them
    (#285); nothing is merged from local files. ``stages`` are the stages the
    experiment registers, in order. A subject without progress, on a protocol
    that does not track it, starts at level 0 of the experiment's only stage.
    Raises :class:`CogmoteConfigError` for stages the experiment does not
    register, progress ``progress_model`` rejects, progress on some subjects
    only, per-subject entries in a stage configuration, a fallback animal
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
                "per-subject overrides belong in the subject's settings"
            )
    tracked = {subject.progress is not None for subject in experiment.subjects}
    if len(tracked) > 1:
        raise CogmoteConfigError("only some subjects have progress")

    def progress(subject: ExperimentSubject) -> Progress:
        if subject.progress is None:
            trained = [stage for stage in stages if stage != IDLE.name()]
            if len(trained) != 1:
                raise CogmoteConfigError(
                    f"{subject.name} has no progress, so its stage is unknown: "
                    "the protocol does not track progress and the experiment "
                    f"registers {len(trained)} stages"
                )
            return progress_model(stage=trained[0])
        try:
            return progress_model.model_validate(subject.progress)
        except ValidationError as error:
            raise CogmoteConfigError(
                f"the progress of {subject.name} is invalid: {error}"
            ) from error

    starts = {subject.id: progress(subject) for subject in experiment.subjects}
    unknown = sorted(
        {p.stage for p in starts.values()}.union(
            s for s in (parameters.default_scene, parameters.fault_fallback) if s
        )
        .union(experiment.stages)
        .union(
            stage
            for subject in experiment.subjects
            for stage in subject.settings.stages
        )
        .difference(stages)
    )
    if unknown:
        raise CogmoteConfigError(
            f"unknown stages {', '.join(unknown)}; "
            f"this experiment registers {', '.join(sorted(stages))}"
        )

    def animal_config(subject: ExperimentSubject) -> AnimalConfig:
        start = starts[subject.id]
        return AnimalConfig(
            rfid_tag=subject.rfid_tags[0],
            name=subject.name,
            stage=start.stage,
            level=start.level,
            stage_overrides=subject.settings.stages,
            progress=(
                start.model_dump(mode="json") if subject.progress is not None else {}
            ),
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
