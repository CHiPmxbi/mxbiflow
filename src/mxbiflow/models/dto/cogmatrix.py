"""What mxbiflow exchanges with CogMatrix: subject progress and the session."""

from pydantic import BaseModel, ConfigDict, Field

from .schema import STAGE_MARKER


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


class CogMatrixSession(BaseModel):
    """The experiment's declaration that a run from cogmote is recorded in CogMatrix (#290).

    Pass it to ``run_experiment(cogmatrix_session=...)``. It holds only what the
    experiment decides; the protocol, subjects and repository come from the
    cogmote configuration, and whether the camera is recorded from its
    ``recording.record_camera``.
    """

    model_config = ConfigDict(frozen=True)

    title: str | None = Field(
        default=None,
        min_length=1,
        description="Session title; by default the device name and session number",
    )
