from PySide6.QtWidgets import QDialog

from ..scene import SceneManager
from .application import require_application
from .experiment_panel import ExperimentPanel
from .mxbi_panel import MXBIPanel
from .panel_source import Rig


def run_wizard(scene_manager: SceneManager, rig: Rig | None = None) -> bool:
    """Run the device and experiment panels of a run started by hand.

    With a ``rig`` the operator may sign in on the device panel, and both panels use the
    rig's source. ``False`` when a panel is closed.
    """
    _application = require_application()

    if MXBIPanel(rig).exec() != QDialog.DialogCode.Accepted:
        return False
    return ExperimentPanel(scene_manager, rig).exec() == QDialog.DialogCode.Accepted
