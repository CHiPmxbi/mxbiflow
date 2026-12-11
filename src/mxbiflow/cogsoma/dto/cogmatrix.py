"""What an experiment declares about CogMatrix: the session of a run."""

from pydantic import BaseModel, ConfigDict, Field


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
