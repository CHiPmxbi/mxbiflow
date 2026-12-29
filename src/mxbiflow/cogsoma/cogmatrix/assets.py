"""The names a run's files get in CogMatrix."""

from collections.abc import Sequence
from pathlib import Path

from ...models.session import Session
from ...utils.logger import logger
from .session_data import SessionData


def files_by_asset(
    session: Session | SessionData, paths: Sequence[Path]
) -> dict[str, Path]:
    """The existing files among ``paths``, in the data root, by asset name.

    A directory stands for every file in it. The session already fixes the date and
    number, so ``<animal>/<date>/<number>/<stage>/<file>`` is ``<animal>/<stage>/<file>``,
    with ``/`` on every system.
    """
    run = session.data_path.parts
    files: dict[str, Path] = {}
    missing: list[str] = []
    for path in paths:
        if path.parts[:2] != run and path.parts[1:3] != run:
            raise ValueError(
                f"cannot upload {path}: it is not in this run's data, "
                f"{session.data_path} or <animal>/{session.data_path}"
            )
        if path.is_absolute() or ".." in path.parts:
            raise ValueError(f"unsafe run path: {path}")
        found = session.data_root / path
        if found.is_dir():
            members = sorted(p for p in found.rglob("*") if p.is_file())
        else:
            members = [found] if found.is_file() else []
        if not members:
            missing.append(str(path))
        for file in members:
            if not file.resolve().is_relative_to(session.data_root.resolve()):
                raise ValueError(f"asset outside the data directory: {file}")
            parts = file.relative_to(session.data_root).parts
            at = 0 if parts[:2] == run else 1
            name = "/".join(parts[:at] + parts[at + 2 :])
            if name in files and files[name] != file:
                raise ValueError(f"duplicate asset path: {name}")
            files[name] = file
    if missing:
        logger.info("nothing to upload at %s", ", ".join(missing))
    return files
