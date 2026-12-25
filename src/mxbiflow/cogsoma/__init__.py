"""The CogSoma integration: everything that talks to cogmote, cogmoteGO or CogMatrix.

An experiment's ``main`` uses it to get its configuration and to send its data.
"""

from .camera.service import Camera
from .cogmatrix.service import CogMatrix
from .cogmote.crash_report import CrashReports
from .cogmote.service import Cogmote
from .dto.remote import RemoteSessionConfig
from .failures import report_failures
from .launch import run_experiment
from .start import load_config, parse_flags

__all__ = [
    "Camera",
    "CogMatrix",
    "Cogmote",
    "CrashReports",
    "RemoteSessionConfig",
    "load_config",
    "parse_flags",
    "report_failures",
    "run_experiment",
]
