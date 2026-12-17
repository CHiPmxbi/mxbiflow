"""What happens when a run does not start or crashes (#350).

An experiment decorates its ``main`` with :func:`report_failures`. A refused run
(:class:`~mxbiflow.errors.RunRefused`) is logged and exits with status 1; a crash,
Ctrl+C among them, is logged and raised; so is a ``main`` that opened
a service (:class:`~mxbiflow.cogsoma.cogmote.Cogmote`,
:class:`~mxbiflow.cogsoma.cogmatrix.CogMatrix`) and returned without finishing it. In
both, systemd gets the reason unless the
run had started, and what ``main`` opened is closed: cogmote is told, the CogMatrix
session ends as aborted, and the device shows the failure. Nothing is uploaded or
written back to the subjects: the data, the camera recording among it, stays in the
run's data directory for a person to look at.
"""

from collections.abc import Callable
from functools import wraps

from ..errors import RunRefused
from ..utils.logger import logger
from ..utils.systemd import notify_failed
from .active_run import ActiveRun, new_run
from .cogmote import Cogmote
from .finishing import run_steps
from .report.crash_report import send_crash_report
from .report.notify import notify
from .report.run_end import FinishStep, RunEnd, RunEndStep


def report_failures(main: Callable[[], None]) -> Callable[[], None]:
    """Report a run ``main`` does not start or that crashes."""

    @wraps(main)
    def reported() -> None:
        run = new_run()
        try:
            main()
            _check_finished(run)
            if run.finishing is not None:
                run.finishing.close()
        except RunRefused as error:
            logger.error("run not started: %s", error)
            # First: the rest may outlast systemd's patience.
            notify_failed(str(error))
            if run.remote:
                _notify_not_started(str(error))
            if run.cogmote is not None:
                _abort(run, run.cogmote, str(error))
            raise SystemExit(1) from error
        except (Exception, KeyboardInterrupt) as error:
            logger.exception("the run crashed")
            if not run.ready:
                notify_failed(f"{type(error).__name__}: {error}")
            if run.cogmote is not None:
                send_crash_report(
                    error,
                    run.cogmote.game.session,
                    device_name=run.cogmote.device_name,
                )
                _abort(run, run.cogmote, "the run crashed; see the crash report")
            elif run.remote:
                _notify_not_started(f"{type(error).__name__}: {error}")
            raise

    return reported


def _check_finished(run: ActiveRun) -> None:
    if run.cogmote is not None and not run.cogmote.finished:
        raise RuntimeError(
            "main opened Cogmote but did not call cogmote.finish() after the run: "
            "the subjects' progress was not saved in cogmote"
        )
    if run.cogmatrix is not None and not run.cogmatrix.finished:
        raise RuntimeError(
            "main opened CogMatrix but did not call cogmatrix.finish() after the run: "
            "nothing was uploaded"
        )


def _notify_not_started(reason: str) -> None:
    try:
        notify("mxbiflow run not started", reason, severity="critical")
    except Exception:  # noqa: BLE001 - the log keeps the reason when cogmoteGO is absent
        logger.exception("cannot send the not-started notification")


def _abort(run: ActiveRun, cogmote: Cogmote, reason: str) -> None:
    """Close what the run opened; the device shows it failed for ``reason``."""
    session = cogmote.game.session
    steps: list[FinishStep] = []
    try:
        if session.start_at is not None and session.end_at is None:
            session.end()
        video = run.camera.stop() if run.camera is not None else None
        if run.cogmatrix is not None and not run.cogmatrix.finished:
            steps.append(run.cogmatrix.abort_step())
        if run.camera is not None and video is not None:
            steps.append(run.camera.export_step(video))
    except Exception:  # noqa: BLE001 - the reason is already reported
        logger.exception("cannot keep the data of the aborted run")
    if run.finishing is None:
        run_end = RunEnd()
    else:  # a service finished before the crash: keep its steps
        run.finishing.close_screen()
        run_end = run.finishing.run_end
    run_end.add([RunEndStep.RUN, *(name for step in steps for name in step.names)])
    run_end.fail([RunEndStep.RUN], reason, retry=False)
    try:
        run_steps(steps, run_end)
    finally:
        run_end.close()
