"""Build the documentation site, English and Chinese, into ``site/``.

Zensical builds one language at a time. The Chinese site shows the English page where
``docs/zh`` has none.
"""

import shutil
import subprocess
from pathlib import Path

ROOT = Path(__file__).parents[1]
ENGLISH = ROOT / "docs" / "en"
CHINESE = ROOT / "docs" / "zh"
# The ``docs_dir`` of zensical.zh.toml.
CHINESE_WITH_ENGLISH = ROOT / "build" / "docs-zh"


def main() -> None:
    shutil.rmtree(ROOT / "site", ignore_errors=True)
    build_site("zensical.en.toml")

    check_translations()
    shutil.rmtree(CHINESE_WITH_ENGLISH, ignore_errors=True)
    shutil.copytree(ENGLISH, CHINESE_WITH_ENGLISH)
    shutil.copytree(CHINESE, CHINESE_WITH_ENGLISH, dirs_exist_ok=True)
    build_site("zensical.zh.toml")


def build_site(config_file: str) -> None:
    command = ["zensical", "build", "--strict", "--clean", "--config-file", config_file]
    subprocess.run(command, cwd=ROOT, check=True)


def check_translations() -> None:
    """Refuse a Chinese page whose English page was renamed or removed."""
    for page in CHINESE.rglob("*.md"):
        path = page.relative_to(CHINESE)
        if not (ENGLISH / path).exists():
            raise SystemExit(f"docs/zh/{path} has no page docs/en/{path}")


if __name__ == "__main__":
    main()
