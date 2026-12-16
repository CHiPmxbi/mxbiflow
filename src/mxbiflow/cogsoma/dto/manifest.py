"""The experiment manifest, as cogmote reads it (CHiPmxbi/mxbiflow#201).

Serialize it ``by_alias``: a schema is ``schema`` in JSON and ``config_schema`` here, since
pydantic models have a ``schema`` method. Schemas and templates stay JSON objects; their
content is the experiment's.
"""

from pydantic import BaseModel, ConfigDict, Field, JsonValue

from ...models.stage_config import StageLevel


class StageManifest(BaseModel):
    """A stage the experiment registers."""

    model_config = ConfigDict(frozen=True)

    name: str
    title: str
    description: str
    levels: tuple[StageLevel, ...]
    """The level IDs; the parameters of each level are in the template."""
    config_schema: dict[str, JsonValue] | None = Field(serialization_alias="schema")
    template: dict[str, JsonValue] | None


class ExperimentManifest(BaseModel):
    """What cogmote needs to know of an installed experiment."""

    model_config = ConfigDict(frozen=True)

    manifest_version: int
    framework: str
    name: str
    version: str
    session: dict[str, JsonValue]
    """The JSON Schema of :class:`~mxbiflow.models.session.SessionConfig`."""
    hardware: dict[str, JsonValue]
    """The JSON Schema of :class:`~mxbiflow.driver.MXBIModel`."""
    remote: dict[str, JsonValue]
    """The JSON Schema of :class:`~mxbiflow.cogsoma.dto.remote.RemoteConfig`."""
    stages: tuple[StageManifest, ...]
