"""The ``x-`` keywords of the JSON Schemas cogmote reads.

Standard keywords cannot say what a value means to the experiment, so a field
whose value is picked from somewhere carries one of these, and cogmote offers a
picker. It shows every other field, also one with a keyword it does not know, as
JSON (#343). A released keyword keeps its meaning; a new meaning gets a new one.

- :data:`STAGE_MARKER` names one of the experiment's registered stages.
- :data:`SUBJECT_MARKER` names one of the configuration's subjects.
- :data:`COGMATRIX_MARKER` marks a CogMatrix record and names its type.
- :data:`COLUMN_MARKER` marks a trial record field as a default column of
  cogmote's live data table (:mod:`mxbiflow.cogsoma.cogmote.trial_event`).
"""

STAGE_MARKER = "x-mxbi-stage"
SUBJECT_MARKER = "x-mxbi-subject"
COGMATRIX_MARKER = "x-cogmatrix"
COLUMN_MARKER = "x-mxbi-column"
