"""Stage configurations: fixed fields plus a level table.

A stage's ``config.json`` maps ``"default"`` to the stage configuration. An animal's own
defaults, its ``SubjectConfig.stages`` entry for the stage, hold only the fields that
differ from the default and are merged over it before pydantic validates the result.
``levels``, the level table, is a list of rows with an ``id``; own defaults name only
the rows they change, and rows merge by ``id``. Every other list is replaced as a whole.
"""

from collections.abc import Callable, Mapping, Sequence
from dataclasses import dataclass
from typing import Any

from pydantic import BaseModel, Field, field_validator

from .levels import Levels

DEFAULT_KEY = "default"
LEVELS_KEY = "levels"
"""The level table's field in a stage configuration, reserved for it."""


class StageLevel(BaseModel):
    """Base of a level table's row: subclasses add the level's parameters."""

    id: int = Field(ge=1, title="Level")


class StageConfig[LevelT: StageLevel](BaseModel):
    """Base of a staged configuration: subclasses add the fixed fields.

    A stage without levels may use any pydantic model as its configuration.
    """

    levels: tuple[LevelT, ...] = Field(
        title="Levels",
        description="One row per level, difficulty increasing with the level",
    )

    @field_validator("levels")
    @classmethod
    def _validate_level_ids(cls, levels: tuple[LevelT, ...]) -> tuple[LevelT, ...]:
        ids = [level.id for level in levels]
        if ids != list(range(1, len(ids) + 1)):
            raise ValueError(
                f"level IDs must be 1, 2, 3, … in order, got {', '.join(map(str, ids))}"
            )
        return levels

    @property
    def last_level(self) -> int:
        return len(self.levels)

    def level(self, id: int) -> LevelT:
        """Return the level ``id``; raises ``ValueError`` when there is none."""
        for level in self.levels:
            if level.id == id:
                return level
        raise ValueError(f"no level {id}; the stage has {len(self.levels)} levels")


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
    """Merge a stage's ``override`` over its ``default``, the level table by row.

    Raises ``ValueError`` for a level without an ``id``.
    """
    merged = _merge(default, override)
    if LEVELS_KEY in default and LEVELS_KEY in override:
        rows = {row["id"]: row for row in rows_of(default[LEVELS_KEY])}
        for row in rows_of(override[LEVELS_KEY]):
            rows[row["id"]] = _merge(rows.get(row["id"], {}), row)
        merged[LEVELS_KEY] = list(rows.values())
    return merged


def overrides_of(
    value: Mapping[str, Any], default: Mapping[str, Any]
) -> dict[str, Any]:
    """The fields of ``value`` that differ from ``default``, the inverse of :func:`merge_overrides`.

    Objects are compared field by field, the level table row by row. A field or a
    level that ``default`` lacks is kept whole.
    """
    overrides = _differences(value, default)
    if LEVELS_KEY in default and LEVELS_KEY in overrides:
        rows = _changed_rows(value[LEVELS_KEY], default[LEVELS_KEY])
        if rows:
            overrides[LEVELS_KEY] = rows
        else:
            del overrides[LEVELS_KEY]
    return overrides


def rows_of(levels: Any) -> list[dict[str, Any]]:
    """``levels`` as rows with an ``id``; raises ``ValueError`` for anything else."""
    if isinstance(levels, list) and all(
        isinstance(row, dict) and isinstance(row.get("id"), int) for row in levels
    ):
        return levels
    raise ValueError(f"{LEVELS_KEY} must be a list of levels, each with an id")


def _merge(default: Mapping[str, Any], override: Mapping[str, Any]) -> dict[str, Any]:
    """Merge ``override`` over ``default``, recursing into objects."""
    merged = dict(default)
    for key, value in override.items():
        base = merged.get(key)
        if isinstance(base, Mapping) and isinstance(value, Mapping):
            merged[key] = _merge(base, value)  # type: ignore[arg-type]
        else:
            merged[key] = value
    return merged


def _differences(
    value: Mapping[str, Any], default: Mapping[str, Any]
) -> dict[str, Any]:
    """The fields of ``value`` that differ from ``default``, recursing into objects."""
    differences: dict[str, Any] = {}
    for key, item in value.items():
        base = default.get(key)
        if isinstance(item, Mapping) and isinstance(base, Mapping):
            nested = _differences(item, base)  # type: ignore[arg-type]
            if nested:
                differences[key] = nested
        elif key not in default or item != base:
            differences[key] = item
    return differences


def _changed_rows(
    levels: Sequence[Mapping[str, Any]], default: Sequence[Mapping[str, Any]]
) -> list[dict[str, Any]]:
    """The rows of ``levels`` that differ from ``default``, each its ID and what differs."""
    rows = {row["id"]: row for row in default}
    changed: list[dict[str, Any]] = []
    for row in levels:
        differences = _differences(row, rows.get(row["id"], {}))
        if differences:
            changed.append({"id": row["id"], **differences})
    return changed


@dataclass(frozen=True)
class StageDefinition:
    """What a run needs to put an animal in a stage and change its configuration there.

    ``default`` returns the stage default, as the run's configuration gives it.
    ``progress`` is what the stage keeps per animal, ``None`` for nothing.
    """

    model: type[BaseModel]
    default: Callable[[], Mapping[str, Any]]
    progress: type[Levels] | None = None
