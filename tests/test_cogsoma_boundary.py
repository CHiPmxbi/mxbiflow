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
