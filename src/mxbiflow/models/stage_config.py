"""Stage configurations: fixed fields plus a level table (CHiPmxbi/mxbiflow#201).

A stage's ``config.json`` maps ``"default"`` to the stage configuration. An
animal's own defaults, its ``AnimalConfig.stages`` entry for the stage (#307),
hold only the fields that differ from the default and are merged over it before
pydantic validates the result. cogmote's stage editor
(cagelab/cogmote#427) generates its form from the stage schema in the manifest,
where ``x-mxbi-levels`` marks the level table, and fields carry ``title``,
``description`` and ``unit`` metadata.
"""

from collections.abc import Callable, Mapping
from dataclasses import dataclass
from typing import Annotated, Any

from pydantic import BaseModel, Field, WithJsonSchema

from ..cogsoma.dto.schema import LEVELS_MARKER

# Level IDs are JSON object keys, so the schema describes them as digit strings.
type LevelID = Annotated[
    int, Field(ge=1), WithJsonSchema({"type": "string", "pattern": "^[1-9][0-9]*$"})
]

DEFAULT_KEY = "default"


class StageConfig[LevelT: BaseModel](BaseModel):
    """Base of a staged configuration: subclasses add the fixed fields.

    A stage without levels may use any pydantic model as its configuration.
    """

    levels: dict[LevelID, LevelT] = Field(
        title="Levels",
        description="One row per level, difficulty increasing with the level",
        json_schema_extra={LEVELS_MARKER: True},
    )


def for_animal[T: BaseModel](
    model: type[T], document: Mapping[str, Any], animal: str
) -> T:
    """Validate the default of ``document`` with ``animal``'s overrides merged over it."""
    if DEFAULT_KEY not in document:
        raise ValueError(f"the stage configuration has no {DEFAULT_KEY!r} entry")
    override = document.get(animal) or {}
    return model.model_validate(merge_overrides(document[DEFAULT_KEY], override))


def merge_overrides(
    default: Mapping[str, Any], override: Mapping[str, Any]
) -> dict[str, Any]:
    """Merge ``override`` over ``default``, recursing into objects such as the level table."""
    merged = dict(default)
    for key, value in override.items():
        base = merged.get(key)
        if isinstance(base, Mapping) and isinstance(value, Mapping):
            merged[key] = merge_overrides(base, value)  # type: ignore[arg-type]
        else:
            merged[key] = value
    return merged


def overrides_of(
    value: Mapping[str, Any], default: Mapping[str, Any]
) -> dict[str, Any]:
    """The fields of ``value`` that differ from ``default``, the inverse of :func:`merge_overrides`.

    Objects are compared field by field, recursing into objects such as the level table.
    A field that ``default`` lacks is kept whole.
    """
    overrides: dict[str, Any] = {}
    for key, item in value.items():
        base = default.get(key)
        if isinstance(item, Mapping) and isinstance(base, Mapping):
            nested = overrides_of(item, base)  # type: ignore[arg-type]
            if nested:
                overrides[key] = nested
        elif key not in default or item != base:
            overrides[key] = item
    return overrides


@dataclass(frozen=True)
class StageDefinition:
    """What a run needs to change a stage's configuration for an animal (#307).

    ``default`` returns the stage default, as the run's configuration gives it.
    """

    model: type[BaseModel]
    default: Callable[[], Mapping[str, Any]]
