"""The experiment manifest, as cogmote reads it (CHiPmxbi/mxbiflow#201).

Serialize it ``by_alias``: a schema is ``schema`` in JSON and ``config_schema`` here, since
pydantic models have a ``schema`` method. Schemas and templates stay JSON objects; their
content is the experiment's.
"""

from enum import StrEnum, auto

from pydantic import BaseModel, ConfigDict, Field, JsonValue


class SettingScope(StrEnum):
    """What cogmote stores a setting for."""

    DEVICE = auto()
    RUN = auto()


class ManifestSetting(BaseModel):
    """One setting cogmote offers, with the JSON Schema of its form."""

    model_config = ConfigDict(frozen=True)

    key: str
    scope: SettingScope
    config_schema: dict[str, JsonValue] = Field(serialization_alias="schema")


class StageLevel(BaseModel):
    """A level of a stage; its parameters are in the stage's template."""

    model_config = ConfigDict(frozen=True)

    id: int


class StageManifest(BaseModel):
    """A stage the experiment registers."""

    model_config = ConfigDict(frozen=True)

    name: str
    title: str
    description: str
    levels: tuple[StageLevel, ...]
    config_schema: dict[str, JsonValue] | None = Field(serialization_alias="schema")
    template: dict[str, JsonValue] | None


class ExperimentManifest(BaseModel):
    """What cogmote needs to know of an installed experiment."""

    model_config = ConfigDict(frozen=True)

    manifest_version: int
    framework: str
    name: str
    version: str
    settings: tuple[ManifestSetting, ...]
    stages: tuple[StageManifest, ...]
