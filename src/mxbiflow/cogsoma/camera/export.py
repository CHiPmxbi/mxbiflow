"""Export a camera recording to standard MP4 files (#245).

MediaMTX's fragmented MP4 has no index, so a browser walks every fragment to open
it. :func:`export_recording` asks MediaMTX's playback server for standard MP4,
without re-encoding, one file per recorded timespan with its WebVTT subtitles
(:mod:`.subtitles`). The exports are uploaded as session data and the segments
deleted (:class:`~mxbiflow.cogsoma.CogMatrix`). An export starts at the first frame
of its timespan and is named like a segment, by its own start.

MediaMTX writes MP4 sizes and offsets in 32 bits, so a file over 4 GiB comes out
corrupt while the request succeeds. A long timespan is split by its bitrate into
files below ``_MP4_LIMIT``, and every export is checked before it gets its name.
"""

import os
import shutil
from collections.abc import Callable, Sequence
from datetime import datetime, timedelta
from pathlib import Path

import httpx

from ...infra.progress import Progress, Step
from ...utils.logger import logger
from .mediamtx import CAMERA_PATH, SEGMENT_NAME_FORMAT, CameraVideo, start_of
from .subtitles import write_subtitles

EXPORT_RECORDING = Step("export_recording", "Export the camera recording")

#: MediaMTX's playback server, enabled on loopback only by ``cagelab.cogmote``.
MEDIAMTX_PLAYBACK = "http://127.0.0.1:9996"

# Well below 4 GiB, because the split assumes an even bitrate.
_MP4_LIMIT = 3 * 2**30
# MediaMTX reads every fragment's header before the first byte of a response.
_EXPORT_TIMEOUT = httpx.Timeout(30.0, read=600.0)


class ExportError(Exception):
    """The recording cannot be exported now; its segments are kept for a retry."""


def export_with_progress(
    recorded: CameraVideo, directory: Path, progress: Progress
) -> None:
    """:func:`export_recording` as the step :data:`EXPORT_RECORDING`."""
    total = sum(s.stat().st_size for s in recorded.segments if s.is_file())
    progress.start(EXPORT_RECORDING, total=total, in_bytes=True)
    written = 0

    def count_written(size: int) -> None:
        nonlocal written
        written += size
        progress.advance(EXPORT_RECORDING, written)

    export_recording(recorded, directory, on_bytes=count_written)
    progress.done(EXPORT_RECORDING)


def export_recording(
    recorded: CameraVideo,
    directory: Path,
    *,
    http: httpx.Client | None = None,
    path: str = CAMERA_PATH,
    on_bytes: Callable[[int], None] = lambda _: None,
) -> None:
    """Fill ``directory`` with the recording's standard MP4 files and their subtitles.

    Raises :class:`ExportError` or :class:`OSError` with the segments untouched; a
    retry starts over, so what an earlier attempt left in ``directory`` is removed.
    """
    _empty(directory)
    segments = _existing(recorded.segments)
    if not segments:
        return
    size = sum(segment.stat().st_size for segment in segments)
    _check_free_space(directory, size)
    start = min(map(start_of, segments))
    if http is None:
        http = httpx.Client(base_url=MEDIAMTX_PLAYBACK, timeout=_EXPORT_TIMEOUT)
    try:
        with http as client:
            spans = _timespans(client, path, start, recorded.stopped)
            files = [
                _export_part(client, path, start, duration, directory, on_bytes)
                for start, duration in _split(spans, size)
            ]
    except httpx.HTTPError as error:
        shutil.rmtree(directory, ignore_errors=True)
        raise ExportError(f"MediaMTX playback at {http.base_url}: {error}") from error
    except ExportError, OSError:
        # Two copies must not stay on a disk that may be full.
        shutil.rmtree(directory, ignore_errors=True)
        raise
    write_subtitles(files, recorded.trials, capture_latency=recorded.capture_latency)
    _sync_names(directory)


def _empty(directory: Path) -> None:
    shutil.rmtree(directory, ignore_errors=True)
    directory.mkdir(parents=True)


def _existing(segments: Sequence[Path]) -> list[Path]:
    """Those that MediaMTX has not deleted; the others are logged."""
    for gone in (segment for segment in segments if not segment.is_file()):
        logger.warning("camera recording %s is gone", gone)
    return [segment for segment in segments if segment.is_file()]


def _check_free_space(directory: Path, size: int) -> None:
    free = shutil.disk_usage(directory).free
    if free < size:
        raise ExportError(
            f"not enough disk space to export the camera recording: "
            f"{size} bytes needed, {free} free"
        )


def _sync_names(directory: Path) -> None:
    """Put the files' names on the disk: the caller then records that the export is
    done, which must not outlive them."""
    descriptor = os.open(directory, os.O_RDONLY)
    try:
        os.fsync(descriptor)
    finally:
        os.close(descriptor)


def _timespans(
    http: httpx.Client, path: str, start: datetime, end: datetime
) -> list[tuple[datetime, float]]:
    response = http.get(
        "/list",
        params={"path": path, "start": start.isoformat(), "end": end.isoformat()},
    )
    response.raise_for_status()
    return [
        (datetime.fromisoformat(span["start"]), span["duration"])
        for span in response.json()
    ]


def _split(
    spans: Sequence[tuple[datetime, float]], size: int
) -> list[tuple[datetime, float]]:
    """Cut the timespans into pieces that stay below ``_MP4_LIMIT`` at their bitrate."""
    longest = _MP4_LIMIT * sum(duration for _, duration in spans) / size
    parts: list[tuple[datetime, float]] = []
    for start, duration in spans:
        offset = 0.0
        while duration - offset > longest:
            parts.append((start + timedelta(seconds=offset), longest))
            offset += longest
        parts.append((start + timedelta(seconds=offset), duration - offset))
    return parts


def _export_part(
    http: httpx.Client,
    path: str,
    start: datetime,
    duration: float,
    directory: Path,
    on_bytes: Callable[[int], None],
) -> Path:
    """Download one MP4; it appears under its name only once it is whole."""
    name = start.astimezone().strftime(SEGMENT_NAME_FORMAT)
    target = directory / f"{name}.mp4"
    partial = directory / f"{name}.mp4.part"
    params = {
        "path": path,
        "start": start.isoformat(),
        "duration": duration,
        "format": "mp4",
    }
    with (
        http.stream("GET", "/get", params=params) as response,
        partial.open("wb") as file,
    ):
        response.raise_for_status()
        for chunk in response.iter_bytes():
            file.write(chunk)
            on_bytes(len(chunk))
        file.flush()
        os.fsync(file.fileno())
    _check_standard_mp4(partial)
    partial.replace(target)
    return target


def _check_standard_mp4(file: Path) -> None:
    """Refuse anything but a whole ``ftyp``, ``moov``, ``mdat`` file.

    MediaMTX ends a response normally when reading a segment fails midway, and
    wraps sizes over 4 GiB, so a clean response proves nothing.
    """
    size = file.stat().st_size
    kinds: list[bytes] = []
    offset = 0
    with file.open("rb") as content:
        while offset < size and len(kinds) < 4:
            content.seek(offset)
            header = content.read(8)
            kinds.append(header[4:8])
            offset += max(int.from_bytes(header[:4]), 8)
    if kinds != [b"ftyp", b"moov", b"mdat"] or offset != size:
        raise ExportError(
            f"MediaMTX gave no whole standard MP4 for {file.stem}: "
            f"boxes {kinds}, {offset} bytes of {size}"
        )
