"""What cogmote and CogMatrix need of a run's configuration (#334, #350)."""

from collections.abc import Mapping
from dataclasses import dataclass
from uuid import UUID

from ...errors import RunRefused
from ...models.session import SessionConfig
from ..dto.remote import CogMatrixConfig, OperatorIdentity, RecordRef


class CogmoteConfigError(RunRefused):
    """The cogmote configuration cannot start a run; the message says why."""


def subject_ids(config: SessionConfig) -> dict[str, str]:
    """Each subject's CogMatrix ID, by its name, the animal's name in the run.

    Raises :class:`CogmoteConfigError` when there is no subject, or one without an ID.
    """
    ids = {subject.name: subject.id for subject in config.subjects if subject.id}
    missing = [s.name for s in config.subjects if s.name not in ids]
    if missing:
        raise CogmoteConfigError(f"no CogMatrix ID for {', '.join(missing)}")
    if not ids:
        raise CogmoteConfigError("the configuration has no subjects")
    return ids


@dataclass(frozen=True)
class CogMatrixTarget:
    """What a run is recorded in CogMatrix with."""

    url: str
    operator: OperatorIdentity
    protocol_id: UUID
    repository_id: UUID
    subject_ids: tuple[UUID, ...]


def cogmatrix_target(
    config: CogMatrixConfig, subjects: Mapping[str, str]
) -> CogMatrixTarget:
    """``subjects`` are the subjects' CogMatrix IDs by name (:func:`subject_ids`).

    Raises :class:`CogmoteConfigError` when the run cannot be recorded.
    """
    if config.url is None or config.operator is None:
        raise CogmoteConfigError(
            "cannot record the run in CogMatrix: the configuration needs "
            "remote.cogmatrix.url and remote.cogmatrix.operator"
        )
    return CogMatrixTarget(
        url=config.url,
        operator=config.operator,
        protocol_id=_record_id("protocol", config.protocol),
        repository_id=_record_id("repository", config.repository),
        subject_ids=tuple(
            _uuid(f"subject {name}", id) for name, id in subjects.items()
        ),
    )


def _record_id(label: str, record: RecordRef | None) -> UUID:
    if record is None:
        raise CogmoteConfigError(
            f"cannot record the run in CogMatrix: choose a {label} in cogmote"
        )
    return _uuid(label, record.id)


def _uuid(label: str, id: str) -> UUID:
    try:
        return UUID(id)
    except ValueError as error:
        raise CogmoteConfigError(
            f"cannot record the run in CogMatrix: the {label} ID {id!r} is not a UUID"
        ) from error
