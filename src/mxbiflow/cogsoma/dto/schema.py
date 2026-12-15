"""JSON Schema for cogmote: generation and the extension keywords it reads.

mxbiflow describes what cogmote edits, its experiment configuration, hardware
configuration and stage configurations, as JSON Schema (2020-12) generated from
pydantic models. Standard keywords cannot say what a value means to the
experiment, so fields carry these ``x-`` keywords for cogmote to act on:

- :data:`STAGE_MARKER` names one of the experiment's registered stages; cogmote
  offers a stage picker.
- :data:`STAGES_MARKER` marks the stage configurations that cogmote's stage
  editor writes (:mod:`mxbiflow.models.stage_config`).
- :data:`LEVELS_MARKER` marks a stage configuration's level table.
- :data:`SUBJECT_MARKER` names one of the configuration's subjects; cogmote
  offers a subject picker.
- :data:`COGMATRIX_MARKER` marks a CogMatrix ID and names its type; cogmote
  offers a picker and checks it.
- :data:`MAPPING_COLUMNS_MARKER` names the two columns of a mapping, its keys and
  its values; cogmote edits the mapping as a table.
- :data:`COLUMN_MARKER` marks a trial record field as a default column of
  cogmote's live data table (:mod:`mxbiflow.models.trial`).
- :data:`ORDER_MARKER` lists an object's properties in declaration order, since
  stores such as PostgreSQL ``jsonb`` do not keep key order; every object
  schema from :func:`inlined_json_schema` carries it.

Fields marked ``readOnly`` are filled by cogmote, not by the operator.
"""

from typing import Any

from pydantic import BaseModel

_SCHEMA_DIALECT = "https://json-schema.org/draft/2020-12/schema"
STAGE_MARKER = "x-mxbi-stage"
STAGES_MARKER = "x-mxbi-stages"
LEVELS_MARKER = "x-mxbi-levels"
SUBJECT_MARKER = "x-mxbi-subject"
COGMATRIX_MARKER = "x-cogmatrix"
MAPPING_COLUMNS_MARKER = "x-mxbi-mapping-columns"
COLUMN_MARKER = "x-mxbi-column"
ORDER_MARKER = "x-mxbi-order"


def inlined_json_schema(model: type[BaseModel]) -> dict[str, Any]:
    """Return the JSON Schema (2020-12) of ``model``.

    References are inlined, so form generators need no ``$ref`` resolution, and
    every object carries its property order in ``x-mxbi-order``.
    """
    schema = model.model_json_schema()
    defs: dict[str, Any] = schema.pop("$defs", {})
    return {"$schema": _SCHEMA_DIALECT, **_inline_refs(schema, defs)}


def _inline_refs(node: Any, defs: dict[str, Any]) -> Any:
    if isinstance(node, list):
        return [_inline_refs(item, defs) for item in node]
    if not isinstance(node, dict):
        return node
    inlined = {key: _inline_refs(value, defs) for key, value in node.items()}
    properties = inlined.get("properties")
    if isinstance(properties, dict) and inlined.get("type") == "object":
        inlined[ORDER_MARKER] = list(properties)
    discriminator = inlined.get("discriminator")
    if isinstance(discriminator, dict) and "mapping" in discriminator:
        # The mapping points into the removed $defs; the oneOf options remain.
        inlined["discriminator"] = {
            k: v for k, v in discriminator.items() if k != "mapping"
        }
    ref = inlined.pop("$ref", None)
    if ref is None:
        return inlined
    target = _inline_refs(defs[ref.removeprefix("#/$defs/")], defs)
    return {**target, **inlined}
