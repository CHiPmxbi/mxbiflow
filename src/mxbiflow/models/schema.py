"""The ``x-`` keywords of mxbiflow's JSON Schemas.

A field whose value is picked from somewhere carries one of these, so that an editor of
the configuration can offer a picker.

- ``STAGE_MARKER`` names one of the experiment's registered stages.
- ``SUBJECT_MARKER`` names one of the configuration's subjects.

- ``COLUMN_MARKER`` marks a trial record field as a default column wherever the
  trials are shown as a table.
"""

STAGE_MARKER = "x-mxbi-stage"
SUBJECT_MARKER = "x-mxbi-subject"

COLUMN_MARKER = "x-mxbi-column"
