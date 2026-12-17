"""What the experiment's ``main`` has opened so far, for :mod:`.failures`.

A process is one run, so there is one :class:`ActiveRun`.
"""

from dataclasses import dataclass
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from .camera.service import Camera
    from .cogmatrix.service import CogMatrix
    from .cogmote.service import Cogmote
    from .finish_steps import FinishSteps


@dataclass
class ActiveRun:
    remote: bool = False
    """cogmote started it, so a refusal is told to the device's subscribers."""
    ready: bool = False
    """systemd knows that the run started."""
    cogmote: Cogmote | None = None
    cogmatrix: CogMatrix | None = None
    camera: Camera | None = None
    finish_steps: FinishSteps | None = None
    """The steps after the run, once the game ended."""


_active = ActiveRun()


def active_run() -> ActiveRun:
    return _active


def new_run() -> ActiveRun:
    global _active
    _active = ActiveRun()
    return _active
