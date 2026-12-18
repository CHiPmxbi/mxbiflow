"""What the outside is told when a run does not start or crashes.

An experiment decorates its ``main`` with :func:`report_failures`. A refused run
(:class:`~mxbiflow.errors.RunRefused`) is logged and exits with status 1; a crash,
Ctrl+C among them, is logged and raised. Either way systemd gets the reason, which
cogmoteGO shows. A refused run started by cogmote is also told to the device's
subscribers.

The services ``main`` opens clean up after themselves when their ``with`` block ends.
"""

import sys
from collections.abc import Callable
from functools import wraps

from ..errors import RunRefused
from ..utils.logger import logger
from .notify import notify
from .systemd import notify_failed


def report_failures(main: Callable[[], None]) -> Callable[[], None]:
    """Report a run ``main`` does not start or that crashes."""

    @wraps(main)
    def reported() -> None:
        try:
            main()
        except RunRefused as error:
            logger.error("run not started: %s", error)
            # First: the rest may outlast systemd's patience.
            notify_failed(str(error))
            if _started_by_cogmote():
                _notify_not_started(str(error))
            raise SystemExit(1) from error
        except (Exception, KeyboardInterrupt) as error:
            logger.exception("the run crashed")
            notify_failed(f"{type(error).__name__}: {error}")
            raise

    return reported


def _started_by_cogmote() -> bool:
    """cogmoteGO starts every run with ``--config``."""
    return any(
        argument == "--config" or argument.startswith("--config=")
        for argument in sys.argv[1:]
    )


def _notify_not_started(reason: str) -> None:
    try:
        notify("mxbiflow run not started", reason, severity="critical")
    except Exception:  # noqa: BLE001 - the log keeps the reason when cogmoteGO is absent
        logger.exception("cannot send the not-started notification")
