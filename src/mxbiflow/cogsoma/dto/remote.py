"""The outer layer of a configuration: a run started through cogmote.

``remote`` says whom the run reports to and where its data goes, next to what mxbiflow's
:class:`~mxbiflow.core.configuration.Configuration` has. The experiment's ``main`` hands
each section to the object that uses it. A field with ``readOnly`` in its JSON Schema is
filled in by cogmote, the others by the operator.
"""

from typing import Any

from pydantic import BaseModel, ConfigDict, Field

from ...core.configuration import Configuration
from ...models.schema import COGMATRIX_MARKER

_READ_ONLY: dict[str, Any] = {"readOnly": True}


class RecordRef(BaseModel):
    """A CogMatrix record."""

    model_config = ConfigDict(frozen=True)

    id: str = Field(min_length=1)
    name: str = ""


class OperatorIdentity(BaseModel):
    """Who last saved the configuration, in CogID."""

    model_config = ConfigDict(frozen=True)

    issuer: str = Field(min_length=1)
    subject: str = Field(min_length=1)


class CogmoteConfig(BaseModel):
    """What :class:`~mxbiflow.cogsoma.Cogmote` uses."""

    model_config = ConfigDict(frozen=True)

    configuration_id: str = Field(
        min_length=1,
        description="The configuration a completed run writes its subjects back to",
        json_schema_extra=_READ_ONLY,
    )
    device_name: str = Field(min_length=1, json_schema_extra=_READ_ONLY)
    send_report: bool = Field(default=False, description="Send the session report")


class CogMatrixConfig(BaseModel):
    """What :class:`~mxbiflow.cogsoma.CogMatrix` uses."""

    model_config = ConfigDict(frozen=True)

    url: str | None = Field(
        default=None,
        min_length=1,
        description="The CogMatrix GraphQL endpoint",
        json_schema_extra=_READ_ONLY,
    )
    operator: OperatorIdentity | None = Field(
        default=None,
        description="For whom the CogMatrix session is created",
        json_schema_extra=_READ_ONLY,
    )
    protocol: RecordRef | None = Field(
        default=None, json_schema_extra={COGMATRIX_MARKER: "protocol"}
    )
    repository: RecordRef | None = Field(
        default=None, json_schema_extra={COGMATRIX_MARKER: "repository"}
    )


class CameraConfig(BaseModel):
    """What :class:`~mxbiflow.cogsoma.Camera` uses."""

    model_config = ConfigDict(frozen=True)

    capture_latency_ms: int = Field(
        default=0,
        ge=0,
        le=1000,
        description="Camera-to-MediaMTX delay that the trial subtitles correct for",
    )


class CogsomaConfig(BaseModel):
    """The section ``remote``: what each CogSoma service of the run uses."""

    model_config = ConfigDict(frozen=True)

    cogmote: CogmoteConfig
    cogmatrix: CogMatrixConfig = CogMatrixConfig()
    camera: CameraConfig | None = Field(
        default=None, description="Record the rig camera; absent to not record"
    )


class RemoteSessionConfig(Configuration):
    """A configuration as cogmote sends it; without ``remote`` the run is local."""

    # Left out of a local run's file, which mxbiflow alone reads too.
    remote: CogsomaConfig | None = Field(
        default=None, exclude_if=lambda remote: remote is None
    )
