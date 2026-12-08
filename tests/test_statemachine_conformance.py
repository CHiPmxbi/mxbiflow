"""The conformance cases: the runner still gives what they hold.

``tests/fixtures/conformance/cases.json`` came from cogforge's TypeScript, the reference
until the editor ran its trials here; ``mxbiflow.statemachine.conformance`` writes it now.
"""

import json
import unittest
from pathlib import Path
from typing import Any

from mxbiflow.statemachine.conformance import run_case

CASES: list[dict[str, Any]] = json.loads(
    (Path(__file__).parent / "fixtures" / "conformance" / "cases.json").read_text(
        encoding="utf-8"
    )
)


class ConformanceTests(unittest.TestCase):
    def test_every_case(self) -> None:
        self.assertGreater(len(CASES), 0)
        for case in CASES:
            with self.subTest(case["name"]):
                self.assertEqual(case["kind"], "trial")
                self.assertEqual(run_case(case), case["expected"])
