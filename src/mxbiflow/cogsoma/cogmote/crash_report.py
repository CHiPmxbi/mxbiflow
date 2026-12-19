"""Crash reports sent through cogmoteGO notifications.

A plain-text report for a raised exception, ending with as much of the log tail as fits.
"""

import json
import socket
import traceback
from dataclasses import dataclass
from datetime import UTC, datetime
from importlib.metadata import PackageNotFoundError, version
from pathlib import Path
from platform import platform, python_version
from types import TracebackType
from typing import Self

from pymotego import MAX_NOTIFICATION_BODY_BYTES

from ...core.path import get_default_log_file_path
from ...gameloop.game import Game
from ...models.animal import StageState
from ...models.session import Session
from ...utils.logger import logger
from ..notify import notify


@dataclass(frozen=True)
class CrashReport:
    """A notification-ready crash report."""

    title: str
    body: str


def _package_version(package: str) -> str:
    try:
        return version(package)
    except PackageNotFoundError:
        return "unknown"


def _environment_summary() -> str:
    return (
        f"Python: {python_version()}\n"
        f"Platform: {platform()}\n"
        f"mxbiflow: {_package_version('mxbiflow')}\n"
        f"pymotego: {_package_version('pymotego')}"
    )


def _stage(stage: StageState) -> str:
    if stage.progress is None:
        return stage.stage_name
    return f"{stage.stage_name} level {stage.progress.level}"


def _session_context(session: Session) -> str:
    """Summary of the session's animals."""
    try:
        animals = [
            f"{animal.name} ({_stage(animal.current_stage)}, trial {animal.trial_id})"
            for animal in session.animals.values()
        ]
        return "\n".join(animals) if animals else "no animals configured"
    except Exception:  # noqa: BLE001 - best-effort context gathering
        return "unavailable"


def _readable(line: str) -> str:
    """The time, level and message of a JSON log line; any other line as it is.

    The rest of the record stays in the file: a logged exception there shows the
    values of variables, which do not belong in a notification.
    """
    try:
        record = json.loads(line)["record"]
        time = record["time"]["repr"][:23]  # to the millisecond
        return f"{time} {record['level']['name']} {record['message']}"
    except ValueError, TypeError, KeyError:
        return line


def _log_tail(log_file: Path, max_bytes: int) -> str | None:
    """Return the last entries of ``log_file`` that fit in ``max_bytes``, readable."""
    if not log_file.exists():
        return None
    try:
        content = log_file.read_text(encoding="utf-8", errors="replace")
    except Exception:  # noqa: BLE001 - best-effort log gathering
        return None
    entries: list[str] = []
    for line in reversed(content.rstrip("\n").split("\n")):
        entry = _readable(line)
        max_bytes -= len(entry.encode()) + 1
        if max_bytes < 0:
            break
        entries.append(entry)
    return "\n".join(reversed(entries))


def _data_places(session: Session) -> str:
    if session.start_at is None:
        return "(none, the session did not start)"
    return (
        f"{session.absolute_data_path}\n"
        f"{session.data_root}/<animal>/{session.data_path}"
    )


def build_crash_report(
    exc: BaseException,
    session: Session,
    log_file: Path,
    *,
    device_name: str,
) -> CrashReport:
    """Build a plain-text crash report for ``exc``. Never raises.

    ``session`` provides the animal context; the tail
    of ``log_file`` fills the space left under the notification size limit.
    """
    now = datetime.now(UTC)
    traceback_text = "".join(
        traceback.format_exception(type(exc), exc, exc.__traceback__)
    )

    body = (
        f"Crash Report - {device_name}\n"
        f"Crash time: {now.astimezone().strftime('%Y-%m-%d %H:%M:%S %Z')}\n"
        f"Exception: {type(exc).__module__}.{type(exc).__qualname__}: "
        f"{str(exc) or '(no message)'}\n"
        f"\nTraceback:\n{traceback_text.rstrip()}\n"
        f"\nSession:\n{_session_context(session)}\n"
        f"\nData, kept on the device and not uploaded:\n{_data_places(session)}\n"
        f"\nEnvironment:\n{_environment_summary()}\n"
    )

    heading = f"\nLog tail ({log_file.name}):\n"
    budget = MAX_NOTIFICATION_BODY_BYTES - len((body + heading).encode())
    if tail := _log_tail(log_file, budget):
        body += heading + tail

    return CrashReport(title=f"{device_name} Crash Report", body=body)


def send_crash_report(
    exc: BaseException, session: Session, *, device_name: str
) -> None:
    """Send a crash report without masking the original exception."""
    try:
        report = build_crash_report(
            exc, session, get_default_log_file_path(), device_name=device_name
        )
        notify(report.title, report.body, severity="critical")
        logger.info("crash report sent: %s", report.title)
    except Exception:  # noqa: BLE001 - never mask the original exception
        logger.exception("failed to send crash report")


class CrashReports:
    """Sends a crash report when its ``with`` block ends with an error, for a local run.

    ``main`` opens it after ``game``. cogmoteGO sends the report to the device's
    subscribers; without cogmoteGO only the log has the error. ``Cogmote`` reports by
    itself.
    """

    def __init__(self, game: Game) -> None:
        self._game = game

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        if isinstance(error, Exception):
            send_crash_report(
                error, self._game.session, device_name=socket.gethostname()
            )
