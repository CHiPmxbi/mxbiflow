"""Write the subjects' configurations back to cogmote when a run completes (#307).

A subject's configuration is where its next run starts: the stage, the level and
per stage its own defaults (:class:`~mxbiflow.models.subject.SubjectConfig`).
Only cogmote stores it (cagelab/cogmote#615). A completed run sends every
subject's configuration through cogmoteGO's ``PUT /subjects`` to the
configuration it started with; the last write wins. An aborted or crashed run
writes nothing back, so the next run starts where this one did.
"""

from collections.abc import Mapping
from dataclasses import dataclass
from typing import Any

from pymotego import SubjectConfig as WrittenConfig
from pymotego import SubjectConfigs

from ...models.session import Session
from ..cogmatrix.target import CogmoteConfigError


@dataclass(frozen=True)
class SubjectWriteBack:
    """Where a run from cogmote writes its subjects' configurations back."""

    configuration_id: str
    subject_ids: Mapping[str, str]
    """Each subject's CogMatrix ID, by its name, the animal's name in the run."""

    def configs(self, session: Session) -> dict[str, dict[str, Any]]:
        """Every subject's configuration now, as JSON, by CogMatrix subject ID.

        Raises :class:`CogmoteConfigError` for an animal that is not a subject.
        """
        configs: dict[str, dict[str, Any]] = {}
        for subject in session.subjects():
            id = self.subject_ids.get(subject.name)
            if id is None:
                raise CogmoteConfigError(
                    f"{subject.name} is not a subject of the cogmote configuration"
                )
            configs[id] = subject.config.model_dump(mode="json")
        return configs

    def send(self, configs: Mapping[str, Mapping[str, Any]]) -> None:
        """Write ``configs`` back; raises :class:`pymotego.ProblemError` when refused."""
        with SubjectConfigs() as subject_configs:
            subject_configs.write_back(
                self.configuration_id,
                {id: WrittenConfig.model_validate(c) for id, c in configs.items()},
            )
