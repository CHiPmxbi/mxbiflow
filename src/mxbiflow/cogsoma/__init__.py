"""The CogSoma integration: everything that talks to cogmote, cogmoteGO or CogMatrix.

An experiment's ``main`` uses it to get its configuration and to send its data.
"""

from .camera.service import Camera
from .cogmatrix.service import CogMatrix
from .cogmote.crash_report import CrashReports
from .cogmote.service import Cogmote
from .dto.remote import RemoteSessionConfig
from .failures import report_failures
from .start import load_config, parse_flags, print_manifest

__all__ = [
    "Camera",
    "CogMatrix",
    "Cogmote",
    "CrashReports",
    "RemoteSessionConfig",
    "load_config",
    "parse_flags",
    "print_manifest",
    "report_failures",
]
