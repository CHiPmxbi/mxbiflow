"""Write the subjects' configurations back to cogmote when a run completes (#307).

A subject's configuration is where its next run starts: the stage, the level and
per stage its own defaults (:class:`~mxbiflow.cogsoma.dto.cogmote.SubjectConfig`).
Only cogmote stores it (cagelab/cogmote#615). A completed run sends every
subject's configuration through cogmoteGO's ``PUT /subjects`` to the
configuration it started with; the last write wins. An aborted or crashed run
writes nothing back, so the next run starts where this one did.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pymotego import Client
from pymotego import SubjectConfig as WrittenConfig

from ...models.session import Session
from ..dto.cogmote import ExperimentConfig
from .cogmote_config import CogmoteConfigError, configuration_id


@dataclass(frozen=True)
class SubjectWriteBack:
    """Where a run from cogmote writes its subjects' configurations back."""

    configuration_id: str
    subject_ids: Mapping[str, str]
    """Each subject's CogMatrix ID, by its name, the animal's name in the run."""

    @classmethod
    def of(
        cls, config: Mapping[str, object], experiment: ExperimentConfig
    ) -> SubjectWriteBack:
        """Raises :class:`CogmoteConfigError` when ``config`` names no configuration."""
        return cls(
            configuration_id=configuration_id(config),
            subject_ids={subject.name: subject.id for subject in experiment.subjects},
        )

    def configs(self, session: Session) -> dict[str, dict[str, Any]]:
        """Every subject's configuration now, as JSON, by CogMatrix subject ID.

        Raises :class:`CogmoteConfigError` for an animal that is not a subject.
        """
        configs: dict[str, dict[str, Any]] = {}
        for animal in session.animal_configs():
            id = self.subject_ids.get(animal.name)
            if id is None:
                raise CogmoteConfigError(
                    f"{animal.name} is not a subject of the cogmote configuration"
                )
            configs[id] = {
                "stage": animal.stage,
                "level": animal.level,
                "stages": animal.stages,
            }
        return configs

    def send(self, configs: Mapping[str, Mapping[str, Any]]) -> None:
        """Write ``configs`` back; raises :class:`pymotego.ProblemError` when refused."""
        with Client() as client:
            client.write_back_subjects(
                self.configuration_id,
                {id: WrittenConfig.model_validate(c) for id, c in configs.items()},
            )
