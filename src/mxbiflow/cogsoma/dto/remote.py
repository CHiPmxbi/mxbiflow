"""One-shot launch request. Only configuration is reusable."""

from uuid import UUID

from pydantic import BaseModel, ConfigDict, Field

from ...models.session_config import SessionConfig


class CogmoteConfig(BaseModel):
    model_config = ConfigDict(frozen=True)
    configuration_id: str = Field(min_length=1)
    revision: str = Field(min_length=1)
    device_name: str = Field(min_length=1)


class CogMatrixConfig(BaseModel):
    model_config = ConfigDict(frozen=True, serialize_by_alias=True)
    experiment_grant_id: UUID = Field(alias="experimentGrantId")


class CogsomaConfig(BaseModel):
    model_config = ConfigDict(frozen=True)
    cogmote: CogmoteConfig | None = None
    cogmatrix: CogMatrixConfig | None = None


class RemoteSessionConfig(BaseModel):
    model_config = ConfigDict(frozen=True)
    configuration: SessionConfig
    context: CogsomaConfig = CogsomaConfig()
