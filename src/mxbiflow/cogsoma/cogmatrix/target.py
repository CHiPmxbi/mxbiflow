"""What CogMatrix needs of a run's configuration."""

import os
from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from ...models.session_config import CogMatrixConfig
from ..errors import CogmoteConfigError


@dataclass(frozen=True)
class CogMatrixTarget:
    """What a run is recorded in CogMatrix with."""

    url: str
    project_id: UUID | None
    repository_id: UUID
    protocol_id: UUID
    subject_ids: tuple[UUID, ...]


def cogmatrix_target(
    config: CogMatrixConfig | None, subjects: Mapping[str, UUID]
) -> CogMatrixTarget:
    """``subjects`` are the subjects' CogMatrix IDs by name (``subject_ids``).

    Raises ``CogmoteConfigError`` when the run cannot be recorded.
    """
    if (
        not config
        or not config.enabled
        or not config.repository_id
        or not config.protocol_id
    ):
        raise CogmoteConfigError(
            "recording requires cogmatrix.repository_id and cogmatrix.protocol_id"
        )
    endpoint = os.getenv("COGMATRIX_ENDPOINT")
    if not endpoint:
        raise CogmoteConfigError("recording requires local COGMATRIX_ENDPOINT")
    return CogMatrixTarget(
        url=endpoint,
        project_id=config.project_id,
        repository_id=config.repository_id,
        protocol_id=config.protocol_id,
        subject_ids=tuple(subjects.values()),
    )
