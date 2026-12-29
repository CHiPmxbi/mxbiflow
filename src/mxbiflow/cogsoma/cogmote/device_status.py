"""The device status and the run summary in cogmote.

The device is ``running`` while the game loop plays. Once that quits, the run summary
goes to the ``run-summary`` broadcast and the steps after the run (ending the CogMatrix
session, uploads, the report) to the device status: ``state`` is ``finishing`` while
they run, then ``failed`` when the run failed, else ``idle``. The steps stay in the status
until the next run starts (``CogmoteStatus.show_running``). Transport failures are best effort. Explicit startup refusals still block play.
"""

import os
import time
from collections.abc import Sequence

from pymotego import Broadcast, DeviceStatus, State, Step
from pymotego.errors import ProblemError

from ...errors import RunRefused
from ...infra.post_processing import SessionSummary
from ...infra.progress import Progress, StepProgress
from ...models.session import Session
from ...utils.logger import logger

#: Broadcast that receives one summary per run.
SUMMARY_BROADCAST = "run-summary"


class CogmoteStatusError(RunRefused):
    """cogmoteGO did not take the run start, so cogmote would not see the run."""


class CogmoteStatus:
    """What cogmote shows of the run: the device status and the run summary.

    The steps after the run reach the status through ``StatusReporter``.
    """

    def show_running(self, session: Session) -> None:
        """Show the device running this session, without the last run's steps.

        Raises ``CogmoteStatusError`` when cogmoteGO explicitly rejects the status.
        """
        try:
            with DeviceStatus() as device_status:
                device_status.patch(
                    timeout=100,
                    state="running",
                    pid=os.getpid(),
                    session_id=str(session.session_id),
                    started_at=session.start_at,
                    steps=None,
                )
        except ProblemError as error:
            raise CogmoteStatusError(
                f"cogmoteGO refused the run start: {error}"
            ) from error
        except Exception as error:  # noqa: BLE001
            logger.warning("local cogmoteGO unavailable: %s", error)

    def clear_summary(self) -> None:
        """Drop the last run's summary."""
        try:
            with Broadcast() as broadcast:
                broadcast.remove(SUMMARY_BROADCAST)
        except Exception as error:  # noqa: BLE001 - cogmoteGO may be absent
            logger.warning("cannot clear the run summary: %s", error)

    def publish_summary(self, summary: SessionSummary) -> None:
        """Show this run's summary in cogmote."""
        try:
            with Broadcast() as broadcast:
                broadcast.publish(SUMMARY_BROADCAST, summary.model_dump_json())
        except Exception as error:  # noqa: BLE001 - the rig screen still shows it
            logger.warning("cannot publish the run summary: %s", error)


class StatusReporter:
    """Shows the device finishing, with the steps after the run, until ``close``.

    A change of a step's state is sent at once, progress within a step at most every
    ``interval_s``.
    """

    def __init__(
        self,
        progress: Progress,
        *,
        device_status: DeviceStatus | None = None,
        interval_s: float = 1.0,
    ) -> None:
        self._progress = progress
        self._device_status = (
            device_status if device_status is not None else DeviceStatus()
        )
        self._interval_s = interval_s
        self._sent_at = 0.0
        self._sent_states: list[str] = []
        self._failing = False
        self._send("finishing", progress.steps)
        progress.on_change(self._changed)

    def close(self) -> None:
        """Send the final state and release the connection."""
        steps = self._progress.steps
        failed = any(
            step.step.name == "run" and step.state == "failed" for step in steps
        )
        self._send("failed" if failed else "idle", steps)
        self._device_status.close()

    def _changed(self) -> None:
        steps = self._progress.steps
        states = [step.state for step in steps]
        if (
            states == self._sent_states
            and time.monotonic() - self._sent_at < self._interval_s
        ):
            return
        self._sent_states = states
        self._send("finishing", steps)

    def _send(self, state: State, steps: Sequence[StepProgress]) -> None:
        self._sent_at = time.monotonic()
        sent = [_status_step(step) for step in steps]
        try:
            if state == "finishing":
                self._device_status.patch(
                    timeout=100, state=state, pid=os.getpid(), steps=sent
                )
            else:
                self._device_status.patch(timeout=100, state=state, steps=sent)
        except Exception:  # noqa: BLE001 - cogmoteGO may be absent
            if not self._failing:
                logger.warning("cannot report the run end steps", exc_info=True)
            self._failing = True
        else:
            self._failing = False


def _status_step(progress: StepProgress) -> Step:
    """``progress`` as the device status has it."""
    counted = progress.total is not None
    return Step(
        name=progress.step.name,
        label=progress.step.label,
        state=progress.state,
        done=progress.done if counted else None,
        total=progress.total,
        unit="bytes" if progress.in_bytes else None,
        reason=progress.reason,
        url=progress.url,
    )
