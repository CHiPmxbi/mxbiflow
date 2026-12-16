"""The ``cogmote`` section of a run's configuration (#343).

cogmote adds it to a configuration it sends. It says where the run writes back
and for whom it is recorded; the experiment's own settings are in ``session``.
"""

from pydantic import BaseModel, ConfigDict, Field


class OperatorIdentity(BaseModel):
    """Who last saved the configuration, in CogID."""

    model_config = ConfigDict(frozen=True)

    issuer: str = Field(min_length=1)
    subject: str = Field(min_length=1)


class CogmoteSection(BaseModel):
    model_config = ConfigDict(frozen=True)

    configuration_id: str = Field(min_length=1)
    """The configuration a completed run writes its subjects back to."""
    device_name: str = Field(min_length=1)
    cogmatrix_url: str | None = Field(default=None, min_length=1)
    """The CogMatrix GraphQL endpoint."""
    operator: OperatorIdentity | None = None
    """For whom the CogMatrix session is created."""
