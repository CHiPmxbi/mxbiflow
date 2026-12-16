"""What a run from cogmote needs besides a local run's configuration (#334, #343)."""

from dataclasses import dataclass
from uuid import UUID

from pydantic import ValidationError

from ...core.configuration import Configuration
from ...errors import RunRefused, reasons
from ...models.session import RecordRef, SessionConfig
from ..dto.cogmote import CogmoteSection, OperatorIdentity


class CogmoteConfigError(RunRefused):
    """The cogmote configuration cannot start a run; the message says why."""


def cogmote_section(configuration: Configuration) -> CogmoteSection:
    """Return the ``cogmote`` section.

    Raises :class:`CogmoteConfigError` when it is missing or invalid.
    """
    if configuration.cogmote is None:
        raise CogmoteConfigError("the configuration has no cogmote section")
    try:
        return CogmoteSection.model_validate(configuration.cogmote, extra="forbid")
    except ValidationError as error:
        raise CogmoteConfigError(
            f"the cogmote section of the configuration is invalid: "
            f"{'; '.join(reasons(error))}"
        ) from error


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


def cogmatrix_target(config: SessionConfig, cogmote: CogmoteSection) -> CogMatrixTarget:
    """Raises :class:`CogmoteConfigError` when the run cannot be recorded."""
    if cogmote.cogmatrix_url is None or cogmote.operator is None:
        raise CogmoteConfigError(
            "cannot record the run in CogMatrix: the cogmote section needs "
            "cogmatrix_url and operator"
        )
    return CogMatrixTarget(
        url=cogmote.cogmatrix_url,
        operator=cogmote.operator,
        protocol_id=_record_id("protocol", config.protocol),
        repository_id=_record_id("repository", config.repository),
        subject_ids=tuple(
            _uuid(f"subject {name}", id) for name, id in subject_ids(config).items()
        ),
    )


def _record_id(label: str, record: RecordRef | None) -> UUID:
    if record is None or record.id is None:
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
