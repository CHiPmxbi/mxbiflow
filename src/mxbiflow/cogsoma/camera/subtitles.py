"""Subtitles that show the trials in a camera recording (#197).

Trials are stamped when they are published and a video is named by its start, both
from the rig's clock, so no cross-device sync is needed. The start is when MediaMTX
received the first frame, which the camera captured ``capture_latency`` earlier: a
trial at ``t`` is at ``t - (start - latency)`` in the video.
"""

from collections.abc import Sequence
from datetime import timedelta
from pathlib import Path

from ...models.trial import TrialMark
from .mediamtx import start_of

_CUE_DURATION = timedelta(seconds=5)


def write_subtitles(
    segments: Sequence[Path],
    trials: Sequence[TrialMark],
    *,
    capture_latency: timedelta,
) -> list[Path]:
    """Write ``<segment>.vtt`` next to each MP4 named by its start, with a cue per trial.

    A cue shows a trial from its end until the next trial, at most
    ``_CUE_DURATION``. A file holds the trials until the next one starts.
    """
    origins = [start_of(segment) - capture_latency for segment in segments]
    written: list[Path] = []
    for index, segment in enumerate(segments):
        origin = origins[index]
        until = origins[index + 1] if index + 1 < len(origins) else None
        marks = [
            mark
            for mark in trials
            if mark.at >= origin and (until is None or mark.at < until)
        ]
        cues: list[str] = []
        for position, mark in enumerate(marks):
            begin = mark.at - origin
            end = begin + _CUE_DURATION
            if position + 1 < len(marks):
                end = min(end, marks[position + 1].at - origin)
            cues.append(f"{_timestamp(begin)} --> {_timestamp(end)}\n{mark.text}\n")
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
