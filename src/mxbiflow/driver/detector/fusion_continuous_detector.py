"""Detector combining a through-beam sensor and an RFID reader."""

from __future__ import annotations

from collections.abc import Callable
from enum import Enum, auto
from threading import Event, Lock, Thread
from time import monotonic, sleep, time
from typing import NamedTuple

from mxbiflow.driver.peripheral.beam_break_sensor.beam_break_sensor import (
    BeamBreakSensor,
)
from mxbiflow.driver.peripheral.rfid.rfid import RFIDReader, RFIDTag
from mxbiflow.utils.logger import rfid_logger

from ..thread_error import ThreadError
from .detector import DetectionResult, DetectorEvent

# ---------------------------------------------------------------------------
# State-machine enums
# ---------------------------------------------------------------------------


class _State(Enum):
    """Internal states of the fusion detector."""

    IDLE = auto()  # Beam clear, no animal
    ANIMAL_PRESENT = auto()  # Beam broken, within the initial RFID window
    ANIMAL_CONFIRMED = auto()  # Beam broken and RFID matched
    ANIMAL_UNCONFIRMED = auto()  # Beam broken, RFID timed out (unknown animal)


class _Event(Enum):
    """Events that drive the state machine."""

    RISING_EDGE = auto()  # Beam just broken  (animal enters)
    FALLING_EDGE = auto()  # Beam just restored (animal leaves)
    RFID_READ = auto()  # Fresh RFID tag obtained during this presence
    TIMEOUT = auto()  # Initial RFID waiting window elapsed while beam broken


# ---------------------------------------------------------------------------
# Transition-table type
# ---------------------------------------------------------------------------

_Notification = tuple[DetectorEvent, DetectionResult]
_Action = Callable[[], _Notification | None]


class _Transition(NamedTuple):
    next_state: _State
    action: _Action


# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------

_RFID_TIMEOUT_S: float = 10.0
_POLL_INTERVAL_S: float = 0.05


# ---------------------------------------------------------------------------
# Detector
# ---------------------------------------------------------------------------


class FusionContinuousDetector:
    """Fuses a through-beam sensor with an RFID reader.

    Implements the ``Detector`` protocol.

    Detection logic
    ---------------
    * **Rising edge** (beam broken — animal arrives): start an RFID window
      controlled by ``rfid_timeout``. If a fresh tag captured after this edge
      is read, emit ``ANIMAL_ENTERED`` with the animal's identity.
      If the window expires without a valid tag, emit
      ``UNKNOWN_ANIMAL_ENTERED`` with ``animal_id=None`` and ``error=True``
      (unknown animal).
      Continue scanning while the animal remains present and emit
      ``ANIMAL_IDENTIFIED`` on the first valid tag after becoming unknown.
      The confirmed identity stays fixed until the animal leaves.
    * **Falling edge** (beam restored — animal leaves): emit ``ANIMAL_LEFT``
      after the optional beam-break filter confirms a stable clear state. No
      recent RFID result is required.
    """

    # ---- construction ----------------------------------------------------

    def __init__(
        self,
        rfid_reader: RFIDReader,
        beam_break_sensor: BeamBreakSensor,
        poll_interval: float = _POLL_INTERVAL_S,
        rfid_timeout: float = _RFID_TIMEOUT_S,
        beam_break_filter_enabled: bool = False,
        beam_break_filter_duration: float = 0.2,
    ) -> None:
        if beam_break_filter_duration <= 0:
            raise ValueError("beam_break_filter_duration must be greater than 0")

        self._rfid_reader = rfid_reader
        self._beam_break_sensor = beam_break_sensor
        self._poll_interval = poll_interval
        self._rfid_timeout = rfid_timeout
        self._beam_break_filter_enabled = beam_break_filter_enabled
        self._beam_break_filter_duration = beam_break_filter_duration

        # Event callbacks: DetectorEvent -> list of subscribers
        self._callbacks: dict[
            DetectorEvent, list[Callable[[DetectionResult], None]]
        ] = {evt: [] for evt in DetectorEvent}

        # State-machine bookkeeping
        self._state: _State = _State.IDLE
        self._prev_beam: bool = False
        self._beam_clear_since: float | None = None
        self._edge_time: float = 0.0
        self._last_tag: RFIDTag | None = None
        self._current_animal: str | None = None

        # Thread control
        self._lock = Lock()
        self._stop_event = Event()
        self._thread: Thread | None = None
        self._thread_error = ThreadError("the RFID and beam detector")

        # fmt: off
        # ---- transition table ------------
        noop = self._noop
        self._table: dict[tuple[_State, _Event], _Transition] = {
            # -- IDLE ------------------------------------------------------
            (_State.IDLE, _Event.RISING_EDGE):  _Transition(_State.ANIMAL_PRESENT, self._on_rising_edge),
            (_State.IDLE, _Event.FALLING_EDGE): _Transition(_State.IDLE, noop),
            (_State.IDLE, _Event.RFID_READ):    _Transition(_State.IDLE, noop),
            (_State.IDLE, _Event.TIMEOUT):      _Transition(_State.IDLE, noop),
            # -- ANIMAL_PRESENT (beam broken, awaiting RFID) ---------------
            (_State.ANIMAL_PRESENT, _Event.RISING_EDGE):  _Transition(_State.ANIMAL_PRESENT, noop),
            (_State.ANIMAL_PRESENT, _Event.FALLING_EDGE): _Transition(_State.IDLE, self._on_left_unconfirmed),
            (_State.ANIMAL_PRESENT, _Event.RFID_READ):    _Transition(_State.ANIMAL_CONFIRMED, self._on_entered_confirmed),
            (_State.ANIMAL_PRESENT, _Event.TIMEOUT):      _Transition(_State.ANIMAL_UNCONFIRMED, self._on_entered_unknown),
            # -- ANIMAL_CONFIRMED (beam broken, RFID matched) --------------
            (_State.ANIMAL_CONFIRMED, _Event.RISING_EDGE):  _Transition(_State.ANIMAL_CONFIRMED, noop),
            (_State.ANIMAL_CONFIRMED, _Event.FALLING_EDGE): _Transition(_State.IDLE, self._on_left_confirmed),
            (_State.ANIMAL_CONFIRMED, _Event.RFID_READ):    _Transition(_State.ANIMAL_CONFIRMED, noop),
            (_State.ANIMAL_CONFIRMED, _Event.TIMEOUT):      _Transition(_State.ANIMAL_CONFIRMED, noop),
            # -- ANIMAL_UNCONFIRMED (beam broken, RFID timed out) ----------
            (_State.ANIMAL_UNCONFIRMED, _Event.RISING_EDGE):  _Transition(_State.ANIMAL_UNCONFIRMED, noop),
            (_State.ANIMAL_UNCONFIRMED, _Event.FALLING_EDGE): _Transition(_State.IDLE, self._on_left_unconfirmed),
            (_State.ANIMAL_UNCONFIRMED, _Event.RFID_READ):    _Transition(_State.ANIMAL_CONFIRMED, self._on_identified),
            (_State.ANIMAL_UNCONFIRMED, _Event.TIMEOUT):      _Transition(_State.ANIMAL_UNCONFIRMED, noop),
        }
        # fmt: on

    # ---- Detector protocol: registration ---------------------------------

    def register_event(
        self,
        event: DetectorEvent,
        callback: Callable[[DetectionResult], None],
    ) -> None:
        """Subscribe *callback* to a specific ``DetectorEvent``."""
        self._callbacks[event].append(callback)

    # ---- Detector protocol: lifecycle ------------------------------------

    def begin(self) -> None:
        """Start the background detection loop."""
        if self._thread is not None and self._thread.is_alive():
            return
        self._rfid_reader.open()
        self._beam_break_sensor.open()
        self._rfid_reader.begin()
        self._stop_event.clear()
        self._thread = Thread(target=self._worker, daemon=True)
        self._thread.start()

    def check(self) -> None:
        """Raise ``DeviceFailed`` when the detection loop failed."""
        self._thread_error.check()

    def quit(self) -> None:
        """Stop the background detection loop and release resources."""
        self._stop_event.set()
        if self._thread is not None:
            self._thread.join()
            self._thread = None
        self._rfid_reader.close()
        self._beam_break_sensor.close()

    # ---- Detector protocol: properties -----------------------------------

    @property
    def current_animal(self) -> str | None:
        """Return the ``animal_id`` of the animal currently on the sensor."""
        with self._lock:
            return self._current_animal

    # ---- internal: worker loop -------------------------------------------

    def _worker(self) -> None:
        """Background loop: poll beam sensor, drive state machine."""
        with self._thread_error.caught():
            while not self._stop_event.is_set():
                self._poll_once()
                sleep(self._poll_interval)

    def _poll_once(self) -> None:
        """Process the beam edge before RFID, then check the waiting timeout."""
        edge = self._detect_edge(monotonic())
        if edge is not None:
            self._dispatch(edge)

        now = time()
        rfid = self._try_read_rfid(now)
        if rfid is not None:
            self._dispatch(rfid)

        timeout = self._check_timeout(now)
        if timeout is not None:
            self._dispatch(timeout)

    # ---- internal: sensor helpers ----------------------------------------

    def _detect_edge(self, now: float) -> _Event | None:
        """Read beam sensor and return a rising / falling edge or *None*."""
        current = self._beam_break_sensor.read()

        if current:
            self._beam_clear_since = None
            if not self._prev_beam:
                self._prev_beam = True
                return _Event.RISING_EDGE
            return None

        if not self._prev_beam:
            return None

        if not self._beam_break_filter_enabled:
            self._prev_beam = False
            return _Event.FALLING_EDGE

        if self._beam_clear_since is None:
            self._beam_clear_since = now
            return None

        if now - self._beam_clear_since < self._beam_break_filter_duration:
            return None

        self._prev_beam = False
        self._beam_clear_since = None
        return _Event.FALLING_EDGE

    def _try_read_rfid(self, now: float) -> _Event | None:
        """Read RFID on-demand and return ``RFID_READ`` if a valid tag is available.

        The RFID reader maintains its own background thread; we simply call
        ``read()`` to retrieve the latest result when the state machine needs it.
        """
        tag = self._rfid_reader.read()
        if tag is None:
            return None
        if self._state == _State.ANIMAL_CONFIRMED:
            if tag.animal_id != self._current_animal:
                rfid_logger.info(
                    "Ignoring RFID identity change while animal remains present",
                    extra={
                        "animal_id": tag.animal_id,
                        "current_animal": self._current_animal,
                    },
                )
            return None
        if self._state not in (_State.ANIMAL_PRESENT, _State.ANIMAL_UNCONFIRMED):
            return None
        if not (
            self._edge_time <= tag.detect_time <= now
            and now - tag.detect_time <= self._rfid_timeout
        ):
            return None
        self._last_tag = tag
        return _Event.RFID_READ

    def _check_timeout(self, now: float) -> _Event | None:
        """Return ``TIMEOUT`` when the RFID window has expired."""
        if (
            self._state == _State.ANIMAL_PRESENT
            and self._edge_time > 0
            and (now - self._edge_time) > self._rfid_timeout
        ):
            return _Event.TIMEOUT
        return None

    # ---- internal: state-machine dispatch --------------------------------

    def _dispatch(self, event: _Event) -> None:
        with self._lock:
            transition = self._table.get((self._state, event))
            if transition is None:
                return
            notification = transition.action()
            self._state = transition.next_state
        if notification is not None:
            self._emit(*notification)

    # ---- internal: result helpers ----------------------------------------

    def _make_result(
        self,
        *,
        animal_id: str | None = None,
        error: bool = False,
    ) -> DetectionResult:
        return DetectionResult(
            timestamp=time(),
            animal_id=animal_id,
            error=error,
        )

    def _emit(self, event: DetectorEvent, result: DetectionResult) -> None:
        """Notify all subscribers of *event*."""
        for cb in self._callbacks[event]:
            cb(result)

    # ---- state-machine actions -------------------------------------------

    def _noop(self) -> None:
        """No side-effect transition."""

    def _on_rising_edge(self) -> None:
        """Beam broken — start RFID acquisition window."""
        self._edge_time = time()

    def _on_entered_confirmed(self) -> _Notification | None:
        """RFID read while beam is broken — identified animal entered."""
        return self._confirm_identity(DetectorEvent.ANIMAL_ENTERED)

    def _on_identified(self) -> _Notification | None:
        """RFID resolved the identity of an animal already reported as unknown."""
        return self._confirm_identity(DetectorEvent.ANIMAL_IDENTIFIED)

    def _confirm_identity(self, event: DetectorEvent) -> _Notification | None:
        if self._last_tag is None:
            return
        animal_id = self._last_tag.animal_id
        self._current_animal = animal_id
        rfid_logger.info(
            "Animal identity confirmed",
            extra={"animal_id": animal_id, "detector_event": event.value},
        )
        return event, self._make_result(animal_id=animal_id)

    def _on_entered_unknown(self) -> _Notification:
        """RFID window expired — unknown animal entered."""
        self._current_animal = None
        rfid_logger.info("RFID waiting window expired; continuing identity scan")
        return DetectorEvent.UNKNOWN_ANIMAL_ENTERED, self._make_result(error=True)

    def _on_left_confirmed(self) -> _Notification:
        """Beam restored after RFID confirmation — animal left."""
        result = self._make_result(animal_id=self._current_animal)
        self._clear_presence()
        return DetectorEvent.ANIMAL_LEFT, result

    def _on_left_unconfirmed(self) -> _Notification:
        """Beam restored before RFID arrived — animal left without ID."""
        result = self._make_result()
        self._clear_presence()
        return DetectorEvent.ANIMAL_LEFT, result

    def _clear_presence(self) -> None:
        self._current_animal = None
        self._last_tag = None
        self._edge_time = 0.0
