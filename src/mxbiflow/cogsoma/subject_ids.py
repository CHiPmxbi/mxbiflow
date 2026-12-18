from uuid import UUID

from ..models.session_config import SessionConfig
from .errors import CogmoteConfigError


def subject_ids(config: SessionConfig) -> dict[str, UUID]:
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
