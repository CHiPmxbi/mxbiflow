"""What CogMatrix does not know of a pending session: where its data is on the rig."""

from datetime import UTC, datetime
from pathlib import Path
from typing import Self

from pydantic import BaseModel, ConfigDict

from ...core.path import get_internal_state_path
from ..camera.mediamtx import CameraVideo

SESSION_DATA = "mxbiflow.json"
"""Its file, next to the record of ``cogmatrix.pending_session``."""


def get_cogmatrix_state_path() -> Path:
    """One directory per session that CogMatrix does not have completely."""
    return get_internal_state_path() / "cogmatrix"


class SessionData(BaseModel):
    """Where the session's data is, and its camera video until that is uploaded.

    Unknown fields are refused.
    """

    model_config = ConfigDict(extra="forbid")

    data_root: Path
    data_path: Path
    camera_video: CameraVideo | None = None
    exported: bool = False
    """The exports of ``camera_video`` are complete, in ``camera/``."""

    @classmethod
    def load(cls, directory: Path) -> Self:
        return cls.model_validate_json((directory / SESSION_DATA).read_text("utf-8"))

    def save(self, directory: Path) -> None:
        tmp = directory / f"{SESSION_DATA}.tmp"
        tmp.write_text(self.model_dump_json(indent=2), encoding="utf-8")
        tmp.replace(directory / SESSION_DATA)

    def places(self) -> str:
        """The directories to look in, for a person."""
        return (
            f"{self.data_root / self.data_path}\n"
            f"{self.data_root / '<animal>' / self.data_path}"
        )

    def last_write(self) -> datetime | None:
        """When the session last wrote data, ``None`` when it wrote nothing."""
        written = (
            *self.data_root.glob(f"{self.data_path}/*"),
            *self.data_root.glob(f"*/{self.data_path}/*/*"),
        )
        last = max((p.stat().st_mtime for p in written if p.is_file()), default=None)
        return datetime.fromtimestamp(last, UTC) if last else None
