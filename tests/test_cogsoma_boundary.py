"""The core does not import the CogSoma integration (#301).

Everything that talks to cogmote, cogmoteGO or CogMatrix is in
``mxbiflow.cogsoma``. Outside it, only the dispatcher (``run.py`` and
``__main__.py``) imports it, and any module may import the schema constants in
``mxbiflow.cogsoma.dto.schema``.
"""

import ast
import unittest
from pathlib import Path

import mxbiflow

PACKAGE = Path(mxbiflow.__file__).parent
COGSOMA = "mxbiflow.cogsoma"
ALLOWED_TARGETS = {"mxbiflow.cogsoma.dto.schema"}
DISPATCHERS = {"mxbiflow.run", "mxbiflow.__main__"}


def module_name(path: Path) -> str:
    parts = path.relative_to(PACKAGE.parent).with_suffix("").parts
    return ".".join(parts[:-1] if parts[-1] == "__init__" else parts)


def imported_modules(path: Path) -> set[str]:
    """Every module ``path`` imports, with relative imports resolved."""
    module = module_name(path)
    package = module if path.name == "__init__.py" else module.rpartition(".")[0]
    found: set[str] = set()
    for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
        if isinstance(node, ast.Import):
            found.update(alias.name for alias in node.names)
        elif isinstance(node, ast.ImportFrom):
            if node.level:
                base = package.split(".")
                base = base[: len(base) - node.level + 1]
                source = ".".join(base + ([node.module] if node.module else []))
            else:
                source = node.module or ""
            found.add(source)
            # `from mxbiflow.cogsoma import dto` imports the submodule.
            found.update(f"{source}.{alias.name}" for alias in node.names)
    return found


def is_cogsoma(module: str) -> bool:
    return module == COGSOMA or module.startswith(COGSOMA + ".")


class CogsomaBoundaryTests(unittest.TestCase):
    def test_the_core_does_not_import_the_cogsoma_integration(self) -> None:
        violations = [
            f"{module_name(path)} imports {target}"
            for path in sorted(PACKAGE.rglob("*.py"))
            if not is_cogsoma(module_name(path))
            and module_name(path) not in DISPATCHERS
            for target in sorted(imported_modules(path))
            if is_cogsoma(target)
            and target not in ALLOWED_TARGETS
            and not any(target.startswith(a + ".") for a in ALLOWED_TARGETS)
            # `from ..cogsoma.dto.schema import X` also yields schema.X.
        ]

        self.assertEqual(violations, [])


if __name__ == "__main__":
    unittest.main()
