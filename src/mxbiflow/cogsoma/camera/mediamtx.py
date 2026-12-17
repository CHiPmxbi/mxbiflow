"""Record the rig camera during a session (#195).

MediaMTX serves the camera on path ``live`` and already encodes it for
live viewing, so recording only remuxes to disk. Recording is switched on for
the session through MediaMTX's local API and off at its end. MediaMTX writes
fragmented MP4, which keeps all but the last second after a crash; after the
session :mod:`.export` makes standard MP4 files of it.

Segment names carry the segment start (``recordPath`` ends in
``%Y-%m-%d_%H-%M-%S-%f``, local time).
"""

import time
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from pydantic import BaseModel

from ...errors import RunRefused
from ...models.trial import TrialMark
from ...utils.logger import logger

#: MediaMTX's API, enabled on loopback only by ``cagelab.cogmote``.
MEDIAMTX_API = "http://127.0.0.1:9997"
#: The MediaMTX path of the camera.
CAMERA_PATH = "live"
#: MediaMTX runs in the desktop account's home with ``recordPath: ./recordings/%path/...``.
RECORDINGS_DIR = Path.home() / "recordings" / CAMERA_PATH

SEGMENT_NAME_FORMAT = "%Y-%m-%d_%H-%M-%S-%f"
# MediaMTX starts a segment at the first frame after recording is switched on.
_START_TOLERANCE = timedelta(seconds=5)


class CameraVideo(BaseModel):
    """A session's recording, kept in the run's record until it is exported."""

    segments: list[Path]
    stopped: datetime
    trials: list[TrialMark]
    capture_latency: timedelta


class CameraStartError(RunRefused):
    """MediaMTX cannot start recording, so the run must not start (#290)."""


class CameraRecording:
    """Records the camera path between :meth:`start` and :meth:`stop`."""

    def __init__(
        self,
        *,
        api_url: str = MEDIAMTX_API,
        path: str = CAMERA_PATH,
        directory: Path = RECORDINGS_DIR,
        http: httpx.Client | None = None,
        settle_s: float = 2.0,
    ) -> None:
        self._url = f"{api_url}/v3/config/paths/patch/{path}"
        self._directory = directory
        self._http = http if http is not None else httpx.Client(timeout=5.0)
        self._settle_s = settle_s
        self._started: datetime | None = None

    def start(self) -> None:
        """Switch recording on.

        Raises :class:`CameraStartError` when MediaMTX refuses.
        """
        started = datetime.now(UTC)
        try:
            self._set_record(True)
        except httpx.HTTPError as error:
            self._http.close()
            raise CameraStartError(
                f"MediaMTX cannot record the camera: {error}"
            ) from error
        self._started = started
        logger.info("camera recording started")

    def stop(
        self, trials: Sequence[TrialMark], *, capture_latency: timedelta
    ) -> CameraVideo | None:
        """Switch recording off and return what it wrote, if anything."""
        started, self._started = self._started, None
        if started is None:
            return None
        self._switch_off()
        self._wait_for_last_part()
        segments = self._segments_since(started)
        logger.info("camera recording stopped: %d segments", len(segments))
        if not segments:
            return None
        return CameraVideo(
            segments=segments,
            stopped=datetime.now(UTC),
            trials=list(trials),
            capture_latency=capture_latency,
        )

    def _switch_off(self) -> None:
        try:
            self._set_record(False)
        except httpx.HTTPError as error:
            # experiment.service switches it off again when the run stops.
            logger.warning("cannot stop the camera recording: %s", error)
        finally:
            self._http.close()

    def _wait_for_last_part(self) -> None:
        # MediaMTX writes the last part of the segment after recording is off.
        time.sleep(self._settle_s)

    def _segments_since(self, started: datetime) -> list[Path]:
        return [
            path
            for path in sorted(self._directory.glob("*.mp4"))
            if (start := segment_start(path)) is not None
            and start >= started - _START_TOLERANCE
        ]

    def _set_record(self, record: bool) -> None:
        self._http.patch(self._url, json={"record": record}).raise_for_status()


def segment_start(segment: Path) -> datetime | None:
    """Return the start time in a MediaMTX segment name, or ``None``."""
    try:
        return datetime.strptime(segment.stem, SEGMENT_NAME_FORMAT).astimezone()
    except ValueError:
        return None


def start_of(segment: Path) -> datetime:
    """Return the start time of a segment; raises :class:`ValueError` for another name."""
    start = segment_start(segment)
    if start is None:
        raise ValueError(f"not a MediaMTX segment name: {segment.name}")
    return start
