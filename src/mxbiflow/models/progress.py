"""How far an animal has got in an experiment (#285)."""

from pydantic import BaseModel, ConfigDict, Field

from ..cogsoma.dto.schema import STAGE_MARKER


class Progress(BaseModel):
    """How far a subject has got: what the scheduler needs to start it.

    An experiment may subclass it to add its own fields, such as stimulus
    parameters an optimizer tunes, and pass the subclass to ``run_experiment``.
    mxbiflow keeps the stage and level; the experiment sets its own fields with
    :meth:`~mxbiflow.models.session.Session.set_progress`. A run from cogmote
    starts from the progress in CogMatrix and records the new one once it
    completes.
    """

    model_config = ConfigDict(frozen=True, title="Progress")

    stage: str = Field(
        min_length=1,
        max_length=200,
        description="Stage the subject trains in; must be registered by the experiment",
        json_schema_extra={STAGE_MARKER: True},
    )
    level: int = Field(default=0, ge=0, description="Level within the stage")
