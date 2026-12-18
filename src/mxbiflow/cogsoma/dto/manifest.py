"""The experiment manifest, as cogmote reads it.

Serialize it ``by_alias``: a schema is ``schema`` in JSON and ``config_schema`` here.
Schemas and templates are JSON objects; their content is the experiment's.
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
    """The level IDs, none for a stage without levels; the parameters of each level are in
    the template."""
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
    cogsoma_config: dict[str, JsonValue]
    """The JSON Schema of :class:`~mxbiflow.cogsoma.dto.remote.CogsomaConfig`."""
    stages: tuple[StageManifest, ...]
