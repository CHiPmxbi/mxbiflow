from collections.abc import Callable
from functools import wraps
from types import TracebackType
from typing import Self

from pymotego import Startup

from ..errors import RunRefused
from ..utils.logger import logger
from .notify import notify


def report_failures(main: Callable[[], None]) -> Callable[[], None]:
    """Report a run ``main`` does not start or that crashes."""

    @wraps(main)
    def reported() -> None:
        try:
            main()
        except RunRefused as error:
            logger.error("run not started: %s", error)
            raise SystemExit(1) from error
        except Exception, KeyboardInterrupt:
            logger.exception("the run crashed")
            raise

    return reported


def managed_launch() -> bool:
    return Startup().managed


class ManagedStartup:
    """One decision for a managed launch. Only the SDK talks to systemd."""

    def __init__(self) -> None:
        self._startup = Startup()
        self._decided = False

    def __enter__(self) -> Self:
        return self

    def ready(self) -> None:
        if self._decided:
            raise RuntimeError("startup already decided")
        self._decided = True
        self._startup.ready()

    def __exit__(
        self,
        kind: type[BaseException] | None,
        error: BaseException | None,
        trace: TracebackType | None,
    ) -> None:
        if self._decided:
            return
        self._decided = True
        if error is None:
            raise RuntimeError("managed launch ended before readiness")
        reason = (
            str(error)
            if isinstance(error, RunRefused)
            else f"{type(error).__name__}: {error}"
        )
        try:
            self._startup.reject(reason)
        except Exception:  # noqa: BLE001 - preserve the original launch failure
            logger.exception("could not report startup refusal")
        if isinstance(error, RunRefused):
            _notify_not_started(reason)


def _notify_not_started(reason: str) -> None:
    try:
        notify("mxbiflow run not started", reason, severity="critical")
    except Exception:  # noqa: BLE001 - the log keeps the reason when cogmoteGO is absent
        logger.exception("cannot send the not-started notification")
