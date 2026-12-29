"""The core does not import the CogSoma integration.

Everything that talks to cogmote, cogmoteGO or CogMatrix is in
``mxbiflow.cogsoma``: the layer between the framework and the libraries that talk to them,
cogmote, pymoteGO and cogmatrix-python. It translates, so the libraries do not know mxbiflow.
"""

import ast
import unittest
from collections.abc import Callable
from pathlib import Path

import mxbiflow

PACKAGE = Path(mxbiflow.__file__).parent
COGSOMA = "mxbiflow.cogsoma"
MEDIAMTX = ("captions", "export", "mediamtx", "subtitles")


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


def violations(
    importers: Callable[[str], bool], forbidden: Callable[[str], bool]
) -> list[str]:
    """What the modules ``importers`` picks import that ``forbidden`` picks."""
    return [
        f"{module_name(path)} imports {target}"
        for path in sorted(PACKAGE.rglob("*.py"))
        if importers(module_name(path))
        for target in sorted(imported_modules(path))
        if forbidden(target)
    ]


def within(*packages: str) -> Callable[[str], bool]:
    return lambda module: any(
        module == package or module.startswith(package + ".") for package in packages
    )


class CogsomaBoundaryTests(unittest.TestCase):
    def test_the_core_does_not_import_the_cogsoma_integration(self) -> None:
        self.assertEqual(
            violations(
                lambda module: not is_cogsoma(module) and module != "mxbiflow.__main__",
                is_cogsoma,
            ),
            [],
        )

    def test_cli_only_imports_run_entry_and_flags(self) -> None:
        self.assertEqual(
            violations(
                within("mxbiflow.__main__"),
                lambda name: (
                    is_cogsoma(name)
                    and name
                    not in {
                        f"{COGSOMA}.launch",
                        f"{COGSOMA}.launch.run_experiment",
                        f"{COGSOMA}.start",
                        f"{COGSOMA}.start.RunFlags",
                    }
                ),
            ),
            [],
        )

    def test_the_core_does_not_import_the_sdks(self) -> None:
        self.assertEqual(
            violations(
                lambda module: not is_cogsoma(module),
                within("cogmote", "pymotego", "cogmatrix"),
            ),
            [],
        )

    def test_personal_configuration_uses_only_the_controller_sdk(self) -> None:
        self.assertEqual(
            violations(within(f"{COGSOMA}.rig"), within("pymotego", "cogmatrix")), []
        )
        self.assertEqual(
            violations(within(f"{COGSOMA}.cogmatrix"), within("pymotego", "cogmote")),
            [],
        )
        self.assertEqual(
            violations(within(f"{COGSOMA}.cogmote"), within("cogmatrix", "cogmote")), []
        )

    def test_cogmote_and_cogmatrix_do_not_know_each_other(self) -> None:
        cogmote = within(f"{COGSOMA}.cogmote")
        cogmatrix = within(f"{COGSOMA}.cogmatrix")

        self.assertEqual(violations(cogmote, cogmatrix), [])
        self.assertEqual(violations(cogmatrix, cogmote), [])

    def test_what_talks_to_mediamtx_does_not_know_mxbiflow(self) -> None:
        library = [f"{COGSOMA}.camera.{name}" for name in MEDIAMTX]
        for module in library:
            self.assertTrue(list(violations(within(module), lambda _: True)), module)

        self.assertEqual(
            violations(
                within(*library),
                lambda module: (
                    within("mxbiflow")(module) and not within(*library)(module)
                ),
            ),
            [],
        )


if __name__ == "__main__":
    unittest.main()
