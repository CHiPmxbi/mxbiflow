"""MediaMTX camera controls. Recording and burned-in monitor text are independent."""

import json
import logging
import re
import shutil
import subprocess
import time
from datetime import datetime
from http.client import HTTPConnection
from pathlib import Path
from typing import Any, Literal

from ...utils.atomic_write import atomic_write

logger = logging.getLogger(__name__)
_STAMP = "%Y-%m-%d_%H-%M-%S-%f"


def _origin(path: Path) -> float:
    return datetime.strptime(path.stem, _STAMP).astimezone().timestamp()


class Camera:
    """One local MediaMTX path. Export every fragment separately, never join gaps."""

    def __init__(
        self,
        source: str = "live",
        *,
        backend: Literal["usb", "rpiCamera"] = "usb",
        port: int = 9997,
    ) -> None:
        if not re.fullmatch(r"[a-zA-Z0-9_-]+", source):
            raise ValueError("invalid camera path")
        self.source = source
        self.backend = backend
        self.port = port
        self._text = Path.home() / ".config/mediamtx/overlay.txt"
        self._raw = Path.home() / "recordings" / source
        self._start_ns = 0
        self._active = False
        self.output: Path | None = None

    def _patch(self, **fields: object) -> None:
        http = HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            http.request(
                "PATCH",
                f"/v3/config/paths/patch/{self.source}",
                json.dumps(fields),
                {"Content-Type": "application/json"},
            )
            response = http.getresponse()
            response.read()
            if response.status != 200:
                raise RuntimeError(
                    f"MediaMTX rejected {list(fields)}: HTTP {response.status}"
                )
        finally:
            http.close()

    def _check_idle(self) -> None:
        http = HTTPConnection("127.0.0.1", self.port, timeout=3)
        try:
            http.request("GET", f"/v3/config/paths/get/{self.source}")
            response = http.getresponse()
            if response.status != 200:
                raise RuntimeError(f"cannot check camera path: HTTP {response.status}")
            config = json.loads(response.read())
            if (
                config.get("record") is not False
                or config.get("recordFormat") != "fmp4"
            ):
                raise RuntimeError("expected an idle fMP4 path")
        finally:
            http.close()

    def set_overlay(self, text: str) -> None:
        if "\x00" in text:
            raise ValueError("NUL in overlay")
        if self.backend == "rpiCamera":
            escaped = text.replace("%", "%%")
            if not escaped.isascii() or not escaped.isprintable() or len(escaped) > 255:
                raise ValueError(
                    "rpiCamera overlay requires at most 255 ASCII bytes after escaping"
                )
            self._patch(
                rpiCameraTextOverlayEnable=bool(text), rpiCameraTextOverlay=escaped
            )
        else:
            atomic_write(self._text, text)

    def clear_overlay(self) -> None:
        self.set_overlay("")

    def start_recording(self) -> None:
        if self.output is None:
            raise RuntimeError("no run directory")
        if self._active or (self.output / ".camera.json").exists():
            raise RuntimeError("recording already started for this run")
        self._check_idle()
        previous = [p.name for p in self._raw.glob("*.mp4")]
        self._start_ns = time.monotonic_ns()
        atomic_write(
            self.output / ".camera.json",
            json.dumps(
                {
                    "source": self.source,
                    "started": time.time(),
                    "previous": previous,
                }
            ),
        )
        self._patch(record=True)
        self._active = True

    def stop_recording(self) -> None:
        if not self._active:
            return
        assert self.output is not None
        try:
            inventory = self.output / ".camera.json"
            info = json.loads(inventory.read_bytes())
            info["ended"] = time.time()
            elapsed = (time.monotonic_ns() - self._start_ns) / 1e9
            if abs(info["ended"] - info["started"] - elapsed) > 0.25:
                info["clock_jump"] = True
            atomic_write(inventory, json.dumps(info))
        finally:
            self._patch(record=False)
            self._active = False
        _finish(self.output, self._raw, info)
        _retain(self.output, self._raw, info["sizes"])

    def close(self) -> None:
        """Always try both operations. A failed video must not undo behavioural progress."""
        for operation in (self.stop_recording, self.clear_overlay):
            try:
                operation()
            except Exception:
                logger.exception("camera cleanup failed: %s", operation.__name__)

    def export(self) -> list[Path]:
        if self.output is None or self._active:
            raise RuntimeError("no stopped recording")
        return export_recording(self.output)


def _finish(run: Path, raw: Path, info: dict[str, Any]) -> None:
    """Freeze only this run's fragments. A timeout leaves the original boundaries."""
    deadline = time.monotonic() + 5
    previous: dict[str, int] = {}
    excluded = set(info["previous"])
    seen: set[str] = set(info.get("seen", []))
    while True:
        names = {
            p.name
            for p in raw.glob("*.mp4")
            if p.name not in excluded
            and info["started"] - 1.25 <= _origin(p) <= info["ended"]
        }
        # Remember even unfinished fragments before stat or header reads can fail.
        if names - seen:
            seen.update(names)
            info["seen"] = sorted(seen)
            atomic_write(run / ".camera.json", json.dumps(info))
        if missing := seen - names:
            raise RuntimeError(f"missing camera segments: {sorted(missing)}")
        sizes = {name: (raw / name).stat().st_size for name in sorted(names)}
        if sizes and sizes == previous and all(_duration(raw / n) > 0 for n in sizes):
            last = raw / max(sizes)
            if _origin(last) + _duration(last) >= info["ended"] - 0.25:
                break
        if time.monotonic() >= deadline:
            raise RuntimeError("MediaMTX did not finalize the recording")
        previous = sizes
        time.sleep(0.1)
    info["sizes"] = sizes
    del info["previous"], info["seen"]
    atomic_write(run / ".camera.json", json.dumps(info))


def _duration(path: Path) -> float:
    """Duration from MediaMTX's finalized version 0 or version 1 movie header."""
    with path.open("rb") as stream:
        data = stream.read(4096).partition(b"mvhd")[2]
    if len(data) < 32:
        return 0
    pos = 20 if data[0] == 1 else 12
    scale = int.from_bytes(data[pos : pos + 4], "big")
    ticks = int.from_bytes(data[pos + 4 : pos + (12 if pos == 20 else 8)], "big")
    return ticks / scale if scale else 0


def _copy(source: Path, target: Path, duration: float) -> None:
    partial = target.with_suffix(".part.mp4")
    try:
        job = subprocess.run(
            [
                "ffmpeg",
                "-v",
                "error",
                "-nostdin",
                "-y",
                "-xerror",
                "-progress",
                "pipe:1",
                "-i",
                str(source),
                "-map",
                "0:v:0",
                "-c:v",
                "copy",
                "-movflags",
                "+faststart",
                str(partial),
            ],
            capture_output=True,
            check=True,
            text=True,
        )
        times = re.findall(r"^out_time_us=(\d+)$", job.stdout, re.MULTILINE)
        if not times or abs(int(times[-1]) / 1e6 - duration) > 0.1:
            raise RuntimeError(f"incomplete camera export: {source.name}")
        partial.replace(target)
    finally:
        partial.unlink(missing_ok=True)


def _retain(run: Path, raw: Path, sizes: dict[str, int]) -> Path:
    retained = run / ".camera-raw"
    retained.mkdir(exist_ok=True)
    for name, size in sizes.items():
        src = raw / name
        dst = retained / name
        if (
            not re.fullmatch(r"\d{4}-\d{2}-\d{2}_\d{2}-\d{2}-\d{2}-\d{6}\.mp4", name)
            or src.is_symlink()
            or dst.is_symlink()
        ):
            raise ValueError(f"invalid segment: {name}")
        if dst.exists():
            if dst.stat().st_size != size:
                raise ValueError(f"changed source: {name}")
            continue
        if src.stat().st_size != size:
            raise ValueError(f"changed source: {name}")
        try:
            dst.hardlink_to(src)
        except OSError:
            partial = dst.with_suffix(".tmp")
            shutil.copy2(src, partial)
            partial.replace(dst)
    return retained


def _continuous_tail(path: Path, duration: float) -> bool:
    """Verify a zero-based constant-rate video without timestamp holes or reordering."""
    packets = subprocess.run(
        [
            "ffmpeg",
            "-v",
            "error",
            "-nostdin",
            "-xerror",
            "-copyts",
            "-i",
            str(path),
            "-map",
            "0:v:0",
            "-c:v",
            "copy",
            "-f",
            "framecrc",
            "-",
        ],
        capture_output=True,
        check=True,
        text=True,
    ).stdout
    scale = re.search(r"^#tb 0: 1/(\d+)$", packets, re.MULTILINE)
    if not scale or int(scale[1]) <= 0:
        return False
    period = expected = 0
    for line in packets.splitlines():
        if line.startswith("#"):
            continue
        _, dts, pts, ticks = map(int, line.split(",", 4)[:4])
        period = period or ticks
        if (
            ticks <= 1
            or (not expected and pts != 0)
            or dts != pts
            or abs(ticks - period) > 1
            or abs(pts - expected) > 1
        ):
            return False
        expected = pts + ticks
    return expected > 0 and abs(expected / int(scale[1]) - duration) <= 0.002


def export_recording(run: Path) -> list[Path]:
    """Retry from a single run's frozen raw inventory. Never delete the source."""
    info = json.loads((run / ".camera.json").read_bytes())
    name = info["source"]
    if not re.fullmatch(r"[a-zA-Z0-9_-]+", name):
        raise ValueError("invalid camera source")
    source = Path.home() / "recordings" / name
    if "ended" not in info:
        info["ended"] = datetime.fromisoformat(
            (run / ".normal-end").read_text()
        ).timestamp()
    if "sizes" not in info:
        _finish(run, source, info)
    raw = _retain(run, source, info["sizes"])
    directory = run / "camera"
    directory.mkdir(exist_ok=True)
    outputs: list[Path] = []
    end = info["started"]
    gaps: list[str] = []
    for file, size in sorted(info["sizes"].items()):
        path = raw / file
        if (
            path.name != file
            or path.suffix != ".mp4"
            or path.is_symlink()
            or path.stat().st_size != size
        ):
            raise ValueError(f"invalid or changed source: {file}")
        origin = _origin(path)
        duration = _duration(path)
        if duration <= 0:
            raise ValueError(f"unfinished camera source: {file}")
        # Allow one initial GOP, then only scheduling jitter between fragments.
        if abs(origin - end) > (0.25 if outputs else 1.25):
            gaps.append(f"{origin - end:+.3f}s before {file}")
        end = origin + duration
        _copy(path, directory / file, duration)
        outputs.append(directory / file)
    tail = end - info["ended"]
    # Buffered frames can arrive faster than wall time. Require independent
    # finalization and packet evidence for any excess beyond scheduling jitter.
    buffered = (
        0.25 < tail <= 1.25
        and bool(outputs)
        and not gaps
        and not info.get("clock_jump")
        and origin < info["ended"]
        and 0 <= path.stat().st_mtime - info["ended"] <= 0.25
        and _continuous_tail(path, duration)
    )
    if abs(tail) > 0.25 and not buffered:
        gaps.append(f"{-tail:+.3f}s at stop")
    if not outputs or gaps:
        raise RuntimeError(f"incomplete recording: {gaps}")
    return outputs
