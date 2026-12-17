"""loguru is the optional ``log`` extra: importing mxbiflow must not need it (#281)."""

import subprocess
import sys
import unittest

_BLOCK_LOGURU_AND_IMPORT = """
import sys

sys.modules["loguru"] = None  # any `import loguru` now raises ImportError

import mxbiflow
import mxbiflow.bootstrap
import mxbiflow.cogsoma.cogmote.crash_report
import mxbiflow.infra.post_processing
"""


class OptionalLoguruTests(unittest.TestCase):
    def test_import_without_loguru(self) -> None:
        result = subprocess.run(
            [sys.executable, "-c", _BLOCK_LOGURU_AND_IMPORT],
            capture_output=True,
            text=True,
            check=False,
        )
        self.assertEqual(result.returncode, 0, result.stderr)


if __name__ == "__main__":
    unittest.main()
