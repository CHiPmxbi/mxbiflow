from dataclasses import dataclass
from datetime import datetime


@dataclass(frozen=True)
class Caption:
    """A line to show in a recording, stamped with the rig's clock."""

    at: datetime
    text: str
