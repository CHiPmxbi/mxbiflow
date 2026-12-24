"""What CogMatrix needs of a run's configuration."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from ..dto.remote import CogMatrixConfig
from ..errors import CogmoteConfigError


@dataclass(frozen=True)
class CogMatrixTarget:
    """What a run is recorded in CogMatrix with."""

    url: str
    experiment_grant_id: UUID
    subject_ids: tuple[UUID, ...]


def cogmatrix_target(
    config: CogMatrixConfig | None, subjects: Mapping[str, UUID]
) -> CogMatrixTarget:
    """``subjects`` are the subjects' CogMatrix IDs by name (``subject_ids``).

    Raises ``CogmoteConfigError`` when the run cannot be recorded.
    """
    if config is None:
        raise CogmoteConfigError(
            "record_cogmatrix requires context.cogmatrix.experimentGrantId"
        )
    endpoint = os.getenv("COGMATRIX_ENDPOINT")
    if not endpoint:
        raise CogmoteConfigError("record_cogmatrix requires local COGMATRIX_ENDPOINT")
    return CogMatrixTarget(
        url=endpoint,
        experiment_grant_id=config.experiment_grant_id,
        subject_ids=tuple(subjects.values()),
    )
