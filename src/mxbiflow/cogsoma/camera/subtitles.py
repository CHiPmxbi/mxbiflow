"""Subtitles of a camera recording (#197), which show the trials.

Captions are stamped when a trial is published and a video is named by its start, both
from the rig's clock, so no cross-device sync is needed. The start is when MediaMTX
received the first frame, which the camera captured ``capture_latency`` earlier: a
caption at ``t`` is at ``t - (start - latency)`` in the video.
"""

from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path

from .captions import Caption
from .mediamtx import start_of

_CUE_DURATION = timedelta(seconds=5)


def write_subtitles(
    segments: Sequence[Path],
    captions: Sequence[Caption],
    *,
    capture_latency: timedelta,
) -> list[Path]:
    """Write ``<segment>.vtt`` next to each MP4 named by its start, with a cue per caption.

    A cue shows a caption from its time until the next one, at most
    ``_CUE_DURATION``. A file holds the captions until the next one starts.
    """
    origins = [start_of(segment) - capture_latency for segment in segments]
    written: list[Path] = []
    for index, segment in enumerate(segments):
        origin = origins[index]
        until = origins[index + 1] if index + 1 < len(origins) else None
        own = [
            caption
            for caption in captions
            if caption.at >= origin and (until is None or caption.at < until)
        ]
        cues: list[str] = []
        for position, caption in enumerate(own):
            begin = caption.at - origin
            end = begin + _CUE_DURATION
            if position + 1 < len(own):
                end = min(end, own[position + 1].at - origin)
            cues.append(f"{_timestamp(begin)} --> {_timestamp(end)}\n{caption.text}\n")
        subtitles = segment.with_suffix(".vtt")
        subtitles.write_text("\n".join(["WEBVTT\n", *cues]), encoding="utf-8")
        written.append(subtitles)
    return written


def _timestamp(offset: timedelta) -> str:
    milliseconds = offset // timedelta(milliseconds=1)
    hours, rest = divmod(milliseconds, 3_600_000)
    minutes, rest = divmod(rest, 60_000)
    seconds, milliseconds = divmod(rest, 1000)
    return f"{hours:02d}:{minutes:02d}:{seconds:02d}.{milliseconds:03d}"
