"""What happens after a run, reported to cogmote (cagelab/cogmote#424).

Once the game loop quits, the run summary goes to the ``run-summary``
broadcast and the steps after the run (ending the CogMatrix session, uploads,
the report) to the device status: ``state`` is ``finishing`` while they run,
then ``failed`` when one failed, else ``idle``. The steps stay in the status
until the next run starts (:meth:`CogmoteStatus.run_started`), so cogmote shows them after the
rig has gone quiet. Status requests are best effort: an absent cogmoteGO never
stops the run from finishing.
"""

import os
import time
from collections.abc import Callable, Iterable
from dataclasses import dataclass
from enum import StrEnum
from threading import Lock

from pymotego import Broadcast, Client, State, Step
from pymotego.errors import ProblemError

from ...errors import RunRefused
from ...infra.post_processing import RunSummary
from ...models.session import Session
from ...utils.logger import logger

#: Broadcast that receives one summary per run.
SUMMARY_BROADCAST = "run-summary"


class RunEndStep(StrEnum):
    """A step after a run; its value is the step's name in the device status."""

    RUN = "run"
    """The run itself, failed when it did not start or crashed."""
    WRITE_BACK = "write_back"
    END_SESSION = "end_session"
    UPLOAD_RESULTS = "upload_results"
    EXPORT_RECORDING = "export_recording"
    UPLOAD_RECORDING = "upload_recording"
    SEND_REPORT = "send_report"

    @property
    def label(self) -> str | None:
        return _LABELS.get(self)


_LABELS = {
    RunEndStep.WRITE_BACK: "Save the subjects' configurations in cogmote",
    RunEndStep.END_SESSION: "End the CogMatrix session",
    RunEndStep.UPLOAD_RESULTS: "Upload the results",
    RunEndStep.EXPORT_RECORDING: "Export the camera recording",
    RunEndStep.UPLOAD_RECORDING: "Upload the camera recording",
    RunEndStep.SEND_REPORT: "Send the report",
}

#: Steps that a CogMatrix sync retries at the next start.
COGMATRIX_STEPS = (
    RunEndStep.END_SESSION,
    RunEndStep.UPLOAD_RESULTS,
    RunEndStep.EXPORT_RECORDING,
    RunEndStep.UPLOAD_RECORDING,
)


@dataclass(frozen=True)
class FinishStep:
    """Something to do after a run, shown as the steps ``names``.

    ``run`` marks them running and done; when it raises, those left are failed
    and the next :class:`FinishStep` still runs.
    """

    names: tuple[RunEndStep, ...]
    run: Callable[[RunEnd], None]


class CogmoteStatusError(RunRefused):
    """cogmoteGO did not take the run start, so cogmote would not see the run."""


class CogmoteStatus:
    """What cogmote shows of the run: the device status and the run summary.

    Only a run from cogmote uses it. The steps after the run reach the status
    through :class:`RunEnd`.
    """

    def run_started(self, session: Session) -> None:
        """Show the device running and drop the last run's steps and summary.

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


class RunEnd:
    """The steps after one run, in order, mirrored to the device status.

    Steps are updated from the thread that runs them; :attr:`steps` may be
    read from any thread. Byte progress is sent at most every
    ``interval_s``; every other change is sent at once.
    """

    def __init__(
        self,
        names: Iterable[RunEndStep] = (),
        *,
        client: Client | None = None,
        interval_s: float = 1.0,
    ) -> None:
        self._lock = Lock()
        self._steps = [
            Step(name=n.value, label=n.label, state="waiting") for n in names
        ]
        self._client = client if client is not None else Client()
        self._interval_s = interval_s
        self._sent_at = 0.0
        self._failing = False
        self._closed = False
        self._send("finishing")

    @property
    def steps(self) -> tuple[Step, ...]:
        with self._lock:
            return tuple(self._steps)

    @property
    def closed(self) -> bool:
        return self._closed

    @property
    def failed(self) -> bool:
        return any(step.state == "failed" for step in self.steps)

    def has(self, name: RunEndStep) -> bool:
        return any(step.name == name for step in self.steps)

    def add(self, names: Iterable[RunEndStep]) -> None:
        """Append the steps ``names``, waiting."""
        added = [Step(name=n.value, label=n.label, state="waiting") for n in names]
        with self._lock:
            self._steps = [*self._steps, *added]
        self._send("finishing")

    def start(
        self,
        name: RunEndStep,
        *,
        done: float | None = None,
        total: float | None = None,
        unit: bool = False,
    ) -> None:
        """Mark ``name`` running; ``unit`` says ``done`` and ``total`` are bytes."""
        self._update(
            name,
            state="running",
            done=done,
            total=total,
            unit="bytes" if unit else None,
        )

    def progress(self, name: RunEndStep, done: float) -> None:
        if (
            self._update(name, done=done, send=False)
            and time.monotonic() - self._sent_at >= self._interval_s
        ):
            self._send("finishing")

    def done(self, name: RunEndStep, *, url: str | None = None) -> None:
        self._update(name, state="done", url=url)

    def fail(self, names: Iterable[RunEndStep], reason: str, *, retry: bool) -> None:
        """Mark every step of ``names`` that is not done as failed."""
        wanted = set(names)
        with self._lock:
            self._steps = [
                step.model_copy(
                    update={"state": "failed", "reason": reason, "retry": retry}
                )
                if step.name in wanted and step.state != "done"
                else step
                for step in self._steps
            ]
        self._send("finishing")

    def close(self) -> None:
        """Send the final state and release the connection."""
        self._send("failed" if self.failed else "idle")
        self._closed = True
        self._client.close()

    def _update(
        self, name: RunEndStep, *, send: bool = True, **changes: object
    ) -> bool:
        with self._lock:
            index = next((i for i, s in enumerate(self._steps) if s.name == name), None)
            if index is None:
                return False
            self._steps[index] = self._steps[index].model_copy(update=changes)
        if send:
            self._send("finishing")
        return True

    def _send(self, state: State) -> None:
        self._sent_at = time.monotonic()
        try:
            if state == "finishing":
                self._client.patch_status(
                    state=state, pid=os.getpid(), steps=self.steps
                )
            else:
                self._client.patch_status(state=state, steps=self.steps)
        except Exception:  # noqa: BLE001 - cogmoteGO may be absent
            if not self._failing:
                logger.warning("cannot report the run end steps", exc_info=True)
            self._failing = True
        else:
            self._failing = False
