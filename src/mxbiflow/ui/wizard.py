from PySide6.QtWidgets import QDialog

from ..scene import SceneManager
from .application import require_application
from .experiment_panel import ExperimentPanel
from .mxbi_panel import MXBIPanel
from .source_panel import SourcePanel


def run_wizard(scene_manager: SceneManager) -> bool:
    """Run the panels of a local run: the source, the device, the experiment.

    Only an offline run is possible for now (#311): it goes on to the device
    and experiment panels, which read and save the experiment's own files.
    """
    _application = require_application()

    for panel in (
        SourcePanel,
        MXBIPanel,
        lambda: ExperimentPanel(scene_manager),
    ):
        if panel().exec() != QDialog.DialogCode.Accepted:
            return False
    return True
