import subprocess
import sys
import unittest


class IndependenceTests(unittest.TestCase):
    def test_cli_without_any_sdk(self) -> None:
        script = """import sys
for sdk in ('cogmatrix','cogmote','pymotego'):
    sys.modules[sdk] = None
from mxbiflow.__main__ import schema
schema()
"""
        result = subprocess.run(
            [sys.executable, "-c", script], capture_output=True, check=True
        )
        self.assertNotIn(b"cogmatrix", result.stdout)

    def test_local_panel_contract(self) -> None:
        from inspect import signature

        from mxbiflow.ui.experiment_panel import ExperimentPanel
        from mxbiflow.ui.mxbi_panel import MXBIPanel
        from mxbiflow.ui.wizard import run_wizard

        for panel in (ExperimentPanel, MXBIPanel):
            self.assertIn("source", signature(panel).parameters)
            self.assertNotIn("rig", signature(panel).parameters)
        self.assertEqual(list(signature(run_wizard).parameters), ["scene_manager"])
