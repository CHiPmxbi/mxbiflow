"""Live trial status and trial broadcasts through cogmoteGO.

Scenes call :meth:`mxbiflow.core.MXBIFlow.publish_trial` once per finished
trial. Requests run on a background thread, so a slow or missing cogmoteGO
never stalls the game loop; failures are logged and dropped.
"""

import json
import os
from collections.abc import Callable, Mapping
from queue import SimpleQueue
from threading import Thread
from typing import Any

from pydantic import BaseModel
from pymotego import Broadcast, DeviceStatus, StatusPatch

from ...models.animal import Animal
from ...models.session import Session
from ...models.trial import split_record, stage_label
from ...utils.logger import logger
from .trial_event import SchemaHint, TrialEvent, schema_hint

#: Broadcast that receives one event per finished trial.
BROADCAST_NAME = "trials"
#: Companion broadcast whose latest event is the schema hint for cogmote's table.
HINT_BROADCAST_NAME = f"{BROADCAST_NAME}.schema"

_CLOSE_TIMEOUT_S = 5.0

type _Job = Callable[[], object]


def clear_trials(broadcast: Broadcast | None = None) -> None:
    """Drop the previous run's trials and hint from the broadcasts.

    cogmoteGO keeps a broadcast's newest events until it is deleted. An absent cogmoteGO
    is not an error.
    """
    owned = broadcast is None
    broadcast = broadcast if broadcast is not None else Broadcast()
    try:
        for name in (BROADCAST_NAME, HINT_BROADCAST_NAME):
            try:
                broadcast.delete(name)
            except Exception as error:  # noqa: BLE001 - cogmoteGO may be absent
                logger.warning("cannot clear the %s broadcast: %s", name, error)
    finally:
        if owned:
            broadcast.close()


class TrialPublisher:
    """Patches the device status and broadcasts each finished trial."""

    def __init__(
        self,
        session: Session,
        *,
        device_status: DeviceStatus | None = None,
        broadcast: Broadcast | None = None,
    ) -> None:
        self._session = session
        self._device_status = (
            device_status if device_status is not None else DeviceStatus()
        )
        self._broadcast = broadcast if broadcast is not None else Broadcast()
        self._hint: SchemaHint | None = None
        self._jobs: SimpleQueue[_Job | None] = SimpleQueue()
        self._failing = False
        self._closed = False
        self._thread = Thread(target=self._run, name="trial-publisher", daemon=True)
        self._thread.start()

    def publish(
        self,
        record: BaseModel | Mapping[str, object],
        *,
        correct: bool | None,
    ) -> None:
        """Queue the status patch and broadcast for the current animal's trial.

        ``correct`` is ``None`` for trials that do not count toward accuracy,
        such as aborted ones. A record model also gives the table its schema hint, published again whenever
        the record model changes.
        """
        animal = self._session.require_current_animal()
        event = self._event(animal, record, correct)
        self._send_status(animal)
        self._send_changed_hint(record)
        self._send_event(event)

    def _event(
        self,
        animal: Animal,
        record: BaseModel | Mapping[str, object],
        correct: bool | None,
    ) -> dict[str, Any]:
        if isinstance(record, BaseModel):
            base_info, data = split_record(record)
        else:
            base_info = None
            data = json.loads(json.dumps(record, default=str))
        return TrialEvent(
            **(base_info or animal.base_info).model_dump(),
            stage=animal.current_stage.stage_name,
            correct=correct,
            session_id=self._session.session_id,
            record=data,
        ).model_dump(mode="json")

    def _send_status(self, animal: Animal) -> None:
        stage = animal.current_stage
        level = None if stage.progress is None else stage.progress.level
        status: StatusPatch = {
            "state": "running",
            "pid": os.getpid(),
            "subject": animal.name,
            "task": stage_label(stage.stage_name, level),
            "started_at": self._session.start_at,
        }
        self._jobs.put(lambda: self._device_status.patch(**status))

    def _send_changed_hint(self, record: BaseModel | Mapping[str, object]) -> None:
        hint = schema_hint(type(record) if isinstance(record, BaseModel) else None)
        if hint == self._hint:
            return
        self._hint = hint
        body = hint.model_dump(mode="json", exclude_none=True)
        self._jobs.put(lambda: self._broadcast.publish(HINT_BROADCAST_NAME, body))

    def _send_event(self, event: dict[str, Any]) -> None:
        self._jobs.put(lambda: self._broadcast.publish(BROADCAST_NAME, event))

    def close(self) -> None:
        """Clear the trial fields, flush queued requests and release connections; a
        second call does nothing.

        The state stays as it is:
        :class:`~mxbiflow.cogsoma.cogmote.device_status.StatusReporter` reports the end
        of the run.
        """
        if self._closed:
            return
        self._closed = True
        self._jobs.put(
            lambda: self._device_status.patch(subject=None, task=None, started_at=None)
        )
        self._jobs.put(None)
        self._thread.join(_CLOSE_TIMEOUT_S)
        if self._thread.is_alive():
            logger.warning(
                "trial publisher did not finish within %ss", _CLOSE_TIMEOUT_S
            )
            return
        self._device_status.close()
        self._broadcast.close()

    def _run(self) -> None:
        while (job := self._jobs.get()) is not None:
            try:
                job()
            except Exception:  # noqa: BLE001 - cogmoteGO may be absent
                if not self._failing:
                    logger.warning("failed to publish trial status", exc_info=True)
                self._failing = True
            else:
                if self._failing:
                    logger.info("trial status publishing recovered")
                self._failing = False
