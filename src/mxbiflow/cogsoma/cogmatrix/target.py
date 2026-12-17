"""What CogMatrix needs of a run's configuration."""

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from ..dto.remote import CogMatrixConfig, OperatorIdentity, RecordRef
from ..errors import CogmoteConfigError


@dataclass(frozen=True)
class CogMatrixTarget:
    """What a run is recorded in CogMatrix with."""

    url: str
    operator: OperatorIdentity
    protocol_id: UUID
    repository_id: UUID
    subject_ids: tuple[UUID, ...]


def cogmatrix_target(
    config: CogMatrixConfig, subjects: Mapping[str, UUID]
) -> CogMatrixTarget:
    """``subjects`` are the subjects' CogMatrix IDs by name (:func:`~mxbiflow.cogsoma.subject_ids.subject_ids`).

    Raises :class:`CogmoteConfigError` when the run cannot be recorded.
    """
    if config.url is None or config.operator is None:
        raise CogmoteConfigError(
            "cannot record the run in CogMatrix: the configuration needs "
            "cogsoma_config.cogmatrix.url and cogsoma_config.cogmatrix.operator"
        )
    return CogMatrixTarget(
        url=config.url,
        operator=config.operator,
        protocol_id=_record_id("protocol", config.protocol),
        repository_id=_record_id("repository", config.repository),
        subject_ids=tuple(subjects.values()),
    )


def _record_id(label: str, record: RecordRef | None) -> UUID:
    if record is None:
        raise CogmoteConfigError(
            f"cannot record the run in CogMatrix: choose a {label} in cogmote"
        )
    return record.id
