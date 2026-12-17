"""The ``x-`` keywords of mxbiflow's JSON Schemas.

A field whose value is picked from somewhere carries one of these, so that an editor of
the configuration can offer a picker.

- :data:`STAGE_MARKER` names one of the experiment's registered stages.
- :data:`SUBJECT_MARKER` names one of the configuration's subjects.
- :data:`COGMATRIX_MARKER` marks a CogMatrix record and names its type.
- :data:`COLUMN_MARKER` marks a trial record field as a default column wherever the
  trials are shown as a table.
"""

STAGE_MARKER = "x-mxbi-stage"
SUBJECT_MARKER = "x-mxbi-subject"
COGMATRIX_MARKER = "x-cogmatrix"
COLUMN_MARKER = "x-mxbi-column"
