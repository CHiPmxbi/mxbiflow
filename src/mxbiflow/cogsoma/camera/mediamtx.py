"""Record the rig camera during a session with MediaMTX.

Recording is switched on for the session through MediaMTX's local API, on path ``live``,
and off at its end. MediaMTX writes fragmented MP4, which keeps all but the last second
after a crash; :mod:`.export` makes standard MP4 files of it.

Segment names carry the segment start (``recordPath`` ends in ``%Y-%m-%d_%H-%M-%S-%f``,
local time).
"""

import logging
import time
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from pathlib import Path

import httpx
from pydantic import BaseModel

from .captions import Caption

logger = logging.getLogger(__name__)

#: MediaMTX's API, enabled on loopback only by ``cagelab.cogmote``.
MEDIAMTX_API = "http://127.0.0.1:9997"
#: The MediaMTX path of the camera.
CAMERA_PATH = "live"
#: MediaMTX runs in the desktop account's home with ``recordPath: ./recordings/%path/...``.
RECORDINGS_DIR = Path.home() / "recordings" / CAMERA_PATH

SEGMENT_NAME_FORMAT = "%Y-%m-%d_%H-%M-%S-%f"
# MediaMTX starts a segment at the first frame after recording is switched on.
_START_TOLERANCE = timedelta(seconds=5)
#: How long :meth:`CameraRecording.stop` waits for MediaMTX to finish the last segment.
_FINISH_LIMIT_S = 5.0


class CameraVideo(BaseModel):
    """A finished recording: what MediaMTX wrote and the captions to show in it."""

    segments: list[Path]
    stopped: datetime
    captions: list[Caption]
    capture_latency: timedelta


class CameraStartError(Exception):
    """MediaMTX cannot start recording."""


class CameraRecording:
    """Records the camera path between :meth:`start` and :meth:`stop`."""

    def __init__(
        self,
        *,
        api_url: str = MEDIAMTX_API,
        path: str = CAMERA_PATH,
        directory: Path = RECORDINGS_DIR,
        http: httpx.Client | None = None,
    ) -> None:
        self._url = f"{api_url}/v3/config/paths/patch/{path}"
        self._directory = directory
        self._http = http if http is not None else httpx.Client(timeout=5.0)
        self._recording_start_at: datetime | None = None

    def start(self) -> None:
        """Switch recording on.

        Raises :class:`CameraStartError` when MediaMTX refuses.
        """
        recording_start_at = datetime.now(UTC)
        try:
            self._set_record(True)
        except httpx.HTTPError as error:
            self._http.close()
            raise CameraStartError(
                f"MediaMTX cannot record the camera: {error}"
            ) from error
        self._recording_start_at = recording_start_at
        logger.info("camera recording started")

    def stop(
        self, captions: Sequence[Caption], *, capture_latency: timedelta
    ) -> CameraVideo | None:
        """Switch recording off and return what it wrote, if anything."""
        recording_start_at, self._recording_start_at = self._recording_start_at, None
        if recording_start_at is None:
            return None
        self._switch_off()
        self._wait_for_last_part(recording_start_at)
        segments = self._segments_since(recording_start_at)
        logger.info("camera recording stopped: %d segments", len(segments))
        if not segments:
            return None
        return CameraVideo(
            segments=segments,
            stopped=datetime.now(UTC),
            captions=list(captions),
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

    def _wait_for_last_part(self, recording_start_at: datetime) -> None:
        """MediaMTX writes the last part of the segment after recording is off."""
        deadline = time.monotonic() + _FINISH_LIMIT_S
        while time.monotonic() < deadline:
            segments = self._segments_since(recording_start_at)
            if segments and is_finished(segments[-1]):
                return
            time.sleep(0.05)
        logger.warning(
            "MediaMTX did not finish a camera recording within %g s", _FINISH_LIMIT_S
        )

    def _segments_since(self, recording_start_at: datetime) -> list[Path]:
        return [
            path
            for path in sorted(self._directory.glob("*.mp4"))
            if (start := segment_start(path)) is not None
            and start >= recording_start_at - _START_TOLERANCE
        ]

    def _set_record(self, record: bool) -> None:
        self._http.patch(self._url, json={"record": record}).raise_for_status()


def is_finished(segment: Path) -> bool:
    """Whether MediaMTX wrote all of ``segment``.

    Its last write puts the duration into the ``mvhd`` box at the start of the file,
    which is zero until then.
    """
    with segment.open("rb") as content:
        _, found, mvhd = content.read(4096).partition(b"mvhd")
    # Version and flags, creation time, modification time and timescale come first.
    return bool(found) and int.from_bytes(mvhd[16:20]) > 0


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
