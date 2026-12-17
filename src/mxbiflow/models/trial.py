"""A trial's record and its mark.

A record model's ``AnimalBaseInfo`` field is the animal's state when the trial started.
:data:`COLUMN` in a field's ``json_schema_extra`` marks it as worth a column wherever the
trials are shown as a table, next to ``unit`` and ``decimals``::

    response_latency_ms: float | None = Field(
        None, title="Reaction time", json_schema_extra={"unit": "ms", "decimals": 0, **COLUMN}
    )
"""

import types
from dataclasses import dataclass
from datetime import datetime
from typing import Any, Union, get_args, get_origin

from pydantic import BaseModel, JsonValue

from .animal import AnimalBaseInfo
from .schema import COLUMN_MARKER

COLUMN: dict[str, JsonValue] = {COLUMN_MARKER: True}


def split_record(
    record: BaseModel,
) -> tuple[AnimalBaseInfo | None, dict[str, JsonValue]]:
    """Split ``record`` into its ``AnimalBaseInfo``, if any, and the rest as JSON.

    The base info is the animal's state when the trial started, so it is the
    event's context rather than the state after settlement (a level up).
    """
    exclude = {
        name
        for name, field in type(record).model_fields.items()
        if is_base_info(field.annotation)
    }
    base_info = next(
        (
            value
            for name in exclude
            if isinstance(value := getattr(record, name), AnimalBaseInfo)
        ),
        None,
    )
    return base_info, record.model_dump(mode="json", exclude=exclude)


def is_base_info(annotation: Any) -> bool:
    """Whether a field with this annotation is the record's ``AnimalBaseInfo``."""
    model = model_of(annotation)
    return model is not None and issubclass(model, AnimalBaseInfo)


def model_of(annotation: Any) -> type[BaseModel] | None:
    """The model an annotation holds as an object, unwrapping ``X | None``."""
    if get_origin(annotation) in (Union, types.UnionType):
        models = [
            model_of(arg) for arg in get_args(annotation) if arg is not type(None)
        ]
        return models[0] if len(models) == 1 else None
    if isinstance(annotation, type) and issubclass(annotation, BaseModel):
        return annotation
    return None


@dataclass(frozen=True)
class TrialMark:
    """A finished trial for the subtitles, stamped with the rig's clock."""

    at: datetime
    animal: str
    stage: str
    level: int
    trial_id: int
    correct: bool | None

    @property
    def text(self) -> str:
        result = {True: "correct", False: "incorrect", None: "-"}[self.correct]
        return (
            f"trial {self.trial_id} | {self.animal} | "
            f"{self.stage}@{self.level} | {result}"
        )
