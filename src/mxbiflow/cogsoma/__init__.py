"""The CogSoma integration: everything that talks to cogmote, cogmoteGO or CogMatrix.

mxbiflow runs an experiment from a complete configuration and does not know where
that came from or where the data goes (#350). Both are here, for the experiment's
``main`` to use.
"""

from .camera.service import Camera
from .cogmatrix.service import CogMatrix
from .cogmote.service import Cogmote
from .failures import report_failures
from .finishing import show_finish_progress
from .start import load_config, parse_flags, print_manifest

__all__ = [
    "Camera",
    "CogMatrix",
    "Cogmote",
    "load_config",
    "parse_flags",
    "print_manifest",
    "report_failures",
    "show_finish_progress",
]
