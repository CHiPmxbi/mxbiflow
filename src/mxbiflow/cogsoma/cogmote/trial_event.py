"""The ``trials`` broadcast event and its schema hint.

An event has the trial's context from mxbiflow at the top level and the experiment's own
record, without its ``AnimalBaseInfo`` field, under ``record``.

The hint describes the columns of cogmote's live data table. It comes from
:class:`TrialEvent` and the record model: field ``title``, and ``unit``, ``decimals``
and :data:`~mxbiflow.models.schema.COLUMN_MARKER` in ``json_schema_extra``
(:mod:`mxbiflow.models.trial`).
"""

from collections.abc import Iterator
from typing import Any

from pydantic import BaseModel, ConfigDict, Field, JsonValue
from pydantic.fields import FieldInfo

from ...models.schema import COLUMN_MARKER
from ...models.trial import COLUMN, is_base_info, model_of

HINT_VERSION = 1

_RECORD = "record"


class TrialEvent(BaseModel):
    """One event of the ``trials`` broadcast, in column order."""

    trial_id: int = Field(title="Trial", json_schema_extra=COLUMN)
    animal: str = Field(title="Animal", json_schema_extra=COLUMN)
    stage: str = Field(title="Stage", json_schema_extra=COLUMN)
    level: int | None = Field(title="Level", json_schema_extra=COLUMN)
    correct: bool | None = Field(title="Correct", json_schema_extra=COLUMN)
    level_trial_id: int | None = Field(title="Level trial")
    animal_session_id: int = Field(title="Animal session")
    animal_session_trial_id: int = Field(title="Animal session trial")
    session_id: int = Field(title="Session")
    record: dict[str, JsonValue]


class FieldHint(BaseModel):
    """How cogmote's table shows one field; absent values are left out."""

    model_config = ConfigDict(frozen=True)

    title: str | None = None
    unit: str | None = None
    decimals: int | None = None


class SchemaHint(BaseModel):
    """The ``trials.schema`` hint: the table's columns, its field titles and units,
    and which objects start expanded. Fields are named by their dotted path."""

    model_config = ConfigDict(frozen=True)

    version: int = HINT_VERSION
    columns: list[str]
    fields: dict[str, FieldHint]
    expanded: list[str]


def schema_hint(record_type: type[BaseModel] | None) -> SchemaHint:
    """Return the hint for events whose record is ``record_type``."""
    fields = list(_fields(TrialEvent, ""))
    if record_type is not None:
        fields += _fields(record_type, f"{_RECORD}.")
    return SchemaHint(
        columns=[path for path, field in fields if _extra(field).get(COLUMN_MARKER)],
        fields={
            path: hint
            for path, field in fields
            if (hint := _field_hint(field)) != FieldHint()
        },
        expanded=[_RECORD] if record_type is not None else [],
    )


def _fields(model: type[BaseModel], prefix: str) -> Iterator[tuple[str, FieldInfo]]:
    """Every field of ``model`` and of the models it holds, by its dotted path."""
    for name, field in model.model_fields.items():
        if is_base_info(field.annotation):
            continue
        path = prefix + name
        yield path, field
        nested = model_of(field.annotation)
        if nested is not None:
            yield from _fields(nested, f"{path}.")


def _extra(field: FieldInfo) -> dict[str, Any]:
    extra = field.json_schema_extra
    return extra if isinstance(extra, dict) else {}


def _field_hint(field: FieldInfo) -> FieldHint:
    extra = _extra(field)
    return FieldHint(
        title=field.title, unit=extra.get("unit"), decimals=extra.get("decimals")
    )
