"""The device status and the run summary in cogmote (cagelab/cogmote#424).

The device is ``running`` while the game loop plays. Once that quits, the run summary
goes to the ``run-summary`` broadcast and the steps after the run (ending the
CogMatrix session, uploads, the report) to the device status: ``state`` is
``finishing`` while they run, then ``failed`` when one failed, else ``idle``. The steps stay in the status
until the next run starts (:meth:`CogmoteStatus.show_running`), so cogmote shows
them after the rig has gone quiet. Only the start needs cogmoteGO: afterwards
requests are best effort, and its absence never stops the run from finishing.
"""

import os
import time
from collections.abc import Sequence

from pymotego import Broadcast, Client, State, Step
from pymotego.errors import ProblemError

from ...errors import RunRefused
from ...infra.post_processing import RunSummary
from ...infra.progress import Progress, StepProgress
from ...models.session import Session
from ...utils.logger import logger

#: Broadcast that receives one summary per run.
SUMMARY_BROADCAST = "run-summary"


class CogmoteStatusError(RunRefused):
    """cogmoteGO did not take the run start, so cogmote would not see the run."""


class CogmoteStatus:
    """What cogmote shows of the run: the device status and the run summary.

    Only a run from cogmote uses it. The steps after the run reach the status
    through :class:`StatusReporter`.
    """

    def show_running(self, session: Session) -> None:
        """Show the device running, without the last run's steps.

        Raises :class:`CogmoteStatusError` when cogmoteGO refuses the status or
        cannot be reached: cogmote would neither show the run nor lock its
        configuration, so the run must not play.
        """
        try:
            with Client() as client:
                client.patch_status(
                    state="running",
                    pid=os.getpid(),
                    started_at=session.start_at,
                    steps=None,
                )
        except ProblemError as error:
            raise CogmoteStatusError(
                f"cogmoteGO refused the run start: {error}"
            ) from error
        except Exception as error:
            raise CogmoteStatusError(
                f"cannot report the run start to cogmoteGO: {error}"
            ) from error

    def clear_summary(self) -> None:
        """Drop the last run's summary."""
        try:
            with Broadcast() as broadcast:
                broadcast.delete(SUMMARY_BROADCAST)
        except ProblemError as error:
            if error.status != 404:
                logger.warning("cannot clear the run summary: %s", error)
        except Exception as error:  # noqa: BLE001 - cogmoteGO may be absent
            logger.warning("cannot clear the run summary: %s", error)

    def publish_summary(self, summary: RunSummary) -> None:
        """Show this run's summary in cogmote."""
        try:
            with Broadcast() as broadcast:
                broadcast.publish(SUMMARY_BROADCAST, summary.model_dump(mode="json"))
        except Exception as error:  # noqa: BLE001 - the rig screen still shows it
            logger.warning("cannot publish the run summary: %s", error)


class StatusReporter:
    """Shows the device finishing, with the steps after the run, until :meth:`close`.

    A change of a step's state is sent at once, progress within a step at most every
    ``interval_s``.
    """

    def __init__(
        self,
        progress: Progress,
        *,
        client: Client | None = None,
        interval_s: float = 1.0,
    ) -> None:
        self._progress = progress
        self._client = client if client is not None else Client()
        self._interval_s = interval_s
        self._sent_at = 0.0
        self._sent_states: list[str] = []
        self._failing = False
        self._send("finishing", progress.steps)
        progress.on_change(self._changed)

    def close(self) -> None:
        """Send the final state and release the connection."""
        steps = self._progress.steps
        failed = any(step.state == "failed" for step in steps)
        self._send("failed" if failed else "idle", steps)
        self._client.close()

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
                self._client.patch_status(state=state, pid=os.getpid(), steps=sent)
            else:
                self._client.patch_status(state=state, steps=sent)
        except Exception:  # noqa: BLE001 - cogmoteGO may be absent
            if not self._failing:
                logger.warning("cannot report the run end steps", exc_info=True)
            self._failing = True
        else:
            self._failing = False


def _status_step(progress: StepProgress) -> Step:
    """``progress`` as the device status has it."""
    counted = progress.total is not None
    failed = progress.state == "failed"
    return Step(
        name=progress.step.name,
        label=progress.step.label,
        state=progress.state,
        done=progress.done if counted else None,
        total=progress.total,
        unit="bytes" if progress.in_bytes else None,
        reason=progress.reason,
        retry=False if failed else None,
        url=progress.url,
    )
