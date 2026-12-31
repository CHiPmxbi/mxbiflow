import json
import os
import unittest
from datetime import datetime
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import Mock, patch

from mxbiflow.driver import Camera, export_recording
from mxbiflow.driver.peripheral import camera


class CameraTests(unittest.TestCase):
    def setUp(self) -> None:
        self.home = Path(self.enterContext(TemporaryDirectory()))
        self.enterContext(patch.dict(os.environ, {"HOME": str(self.home)}))
        self.raw = self.home / "recordings/live"
        self.raw.mkdir(parents=True)
        self.overlay = self.home / ".config/mediamtx/overlay.txt"
        self.device = Camera()
        self.device.output = self.home
        self.http = self.enterContext(
            patch.object(camera, "HTTPConnection")
        ).return_value
        self.response = self.http.getresponse.return_value
        self.response.status = 200
        self.response.read.return_value = b'{"record":false,"recordFormat":"fmp4"}'

    def test_preview_and_capture_independent(self) -> None:
        self.device.set_overlay("100%: %{n} 🐾")
        when = datetime.strptime("2026-01-02", "%Y-%m-%d").astimezone().timestamp()
        self.enterContext(
            patch.object(camera.time, "time", side_effect=[when, when + 1])
        )
        self.device.start_recording()
        self.assertEqual(self.overlay.read_text(), "100%: %{n} 🐾")
        self.device.clear_overlay()
        self.assertEqual(self.overlay.read_bytes(), b"")
        self.device.set_overlay("Trial 2")
        self.assertEqual(self.http.request.call_count, 2)
        self.segment("2026-01-02_00-00-00-000000.mp4")
        self.device.stop_recording()
        self.assertEqual(self.overlay.read_text(), "Trial 2")
        self.device.close()
        self.assertEqual(self.overlay.read_bytes(), b"")
        self.assertEqual(
            [
                json.loads(call.args[2])
                for call in self.http.request.call_args_list
                if call.args[0] == "PATCH"
            ],
            [{"record": True}, {"record": False}],
        )

    def segment(self, name: str, duration_ms: int = 1000) -> Path:
        p = self.raw / name
        p.write_bytes(
            b"mvhd"
            + bytes(12)
            + (1000).to_bytes(4, "big")
            + duration_ms.to_bytes(4, "big")
            + bytes(80)
        )
        return p

    def test_never_take_over(self) -> None:
        for record, fmt in [(True, "fmp4"), (False, "mpegts")]:
            self.response.read.return_value = json.dumps(
                {"record": record, "recordFormat": fmt}
            ).encode()
            with self.assertRaises(RuntimeError):
                self.device.start_recording()
            self.device.close()
        self.assertEqual(
            [c.args[0] for c in self.http.request.call_args_list], ["GET", "GET"]
        )

    def test_pi_escapes_only_the_native_formatter(self) -> None:
        pi = Camera(backend="rpiCamera")
        for text in ("bad\nline", "☃", "%" * 128):
            with self.assertRaises(ValueError):
                pi.set_overlay(text)
        pi.set_overlay("90%")
        pi.close()
        self.assertEqual(
            [json.loads(c.args[2]) for c in self.http.request.call_args_list],
            [
                {"rpiCameraTextOverlay": "90%%", "rpiCameraTextOverlayEnable": True},
                {"rpiCameraTextOverlay": "", "rpiCameraTextOverlayEnable": False},
            ],
        )

    def test_retention_and_missing_intervals(self) -> None:
        when = datetime.strptime("2026-01-02", "%Y-%m-%d").astimezone().timestamp()
        with patch.object(camera.time, "time", side_effect=[when, when + 4]):
            self.device.start_recording()
            a = self.segment("2026-01-02_00-00-00-000000.mp4")
            b = self.segment("2026-01-02_00-00-03-000000.mp4")
            self.device.stop_recording()
        a.unlink()
        b.unlink()
        with (
            patch.object(camera, "_copy") as copy,
            self.assertRaisesRegex(RuntimeError, "incomplete recording"),
        ):
            export_recording(self.home)
        self.assertEqual(copy.call_count, 2)
        (self.home / ".camera-raw" / a.name).write_bytes(b"truncated")
        with self.assertRaisesRegex(ValueError, "changed source"):
            self.device.export()

    def test_late_segment_only_recovers_its_own_run(self) -> None:
        when = datetime.strptime("2026-01-02", "%Y-%m-%d").astimezone().timestamp()
        with patch.object(camera.time, "time", side_effect=[when, when + 1]):
            self.device.start_recording()
            with (
                patch.object(camera.time, "monotonic", side_effect=[0, 6]),
                self.assertRaisesRegex(RuntimeError, "finalize"),
            ):
                self.device.stop_recording()
        marker = json.loads((self.home / ".camera.json").read_bytes())
        self.assertEqual(marker["ended"], when + 1)
        self.segment("2026-01-02_00-00-02-000000.mp4")
        late = self.segment("2026-01-02_00-00-00-000000.mp4")
        with patch.object(camera, "_copy"):
            self.assertEqual(self.device.export(), [self.home / "camera" / late.name])

    def test_short_tail_lost_after_timeout_blocks_retry_until_restored(self) -> None:
        when = datetime.strptime("2026-01-02", "%Y-%m-%d").astimezone().timestamp()
        with patch.object(camera.time, "time", side_effect=[when, when + 1.1]):
            self.device.start_recording()
            first = self.segment("2026-01-02_00-00-00-000000.mp4")
            tail = self.raw / "2026-01-02_00-00-01-000000.mp4"
            tail.touch()
            with (
                patch.object(camera.time, "monotonic", side_effect=[0, 0, 6]),
                self.assertRaisesRegex(RuntimeError, "finalize"),
            ):
                self.device.stop_recording()

        info = json.loads((self.home / ".camera.json").read_bytes())
        self.assertEqual(info["seen"], [first.name, tail.name])
        tail.unlink()
        # The first second alone passes the 250 ms timing check.
        with patch.object(camera, "_copy") as copy:
            with self.assertRaisesRegex(RuntimeError, "missing.*" + tail.name):
                export_recording(self.home)
            copy.assert_not_called()
            self.assertNotIn(
                "sizes", json.loads((self.home / ".camera.json").read_bytes())
            )
            self.segment(tail.name, duration_ms=100)
            outputs = export_recording(self.home)
        self.assertEqual([p.name for p in outputs], [first.name, tail.name])

    def test_new_fragment_is_saved_before_read_failure(self) -> None:
        when = datetime.strptime("2026-01-02", "%Y-%m-%d").astimezone().timestamp()
        with patch.object(camera.time, "time", side_effect=[when, when + 1.1]):
            self.device.start_recording()
            first = self.segment("2026-01-02_00-00-00-000000.mp4")
            tail = self.raw / "2026-01-02_00-00-01-000000.mp4"

            def arrive(_delay: float) -> None:
                tail.touch(exist_ok=True)

            with (
                patch.object(camera.time, "sleep", side_effect=arrive),
                patch.object(camera, "_duration", side_effect=OSError("read failure")),
                self.assertRaisesRegex(OSError, "read failure"),
            ):
                self.device.stop_recording()
        info = json.loads((self.home / ".camera.json").read_bytes())
        self.assertEqual(info["seen"], [first.name, tail.name])
        self.assertNotIn("sizes", info)

    def test_interruption_before_inventory_end_needs_normal_exit_proof(self) -> None:
        when = datetime.strptime("2026-01-02", "%Y-%m-%d").astimezone().timestamp()
        earlier = self.segment("2026-01-01_23-59-59-000000.mp4")
        with patch.object(camera.time, "time", return_value=when):
            self.device.start_recording()
        part = self.segment("2026-01-02_00-00-00-000000.mp4")
        with self.assertRaises(FileNotFoundError):
            export_recording(self.home)
        (self.home / ".normal-end").write_text(
            datetime.fromtimestamp(when + 1).astimezone().isoformat()
        )
        with patch.object(camera, "_copy"):
            self.assertEqual(
                export_recording(self.home), [self.home / "camera" / part.name]
            )
        self.assertNotIn(
            earlier.name, json.loads((self.home / ".camera.json").read_bytes())["sizes"]
        )

    def test_retention_retries_after_disk_full(self) -> None:
        when = datetime.strptime("2026-01-02", "%Y-%m-%d").astimezone().timestamp()
        with patch.object(camera.time, "time", side_effect=[when, when + 1]):
            self.device.start_recording()
            segment = self.segment("2026-01-02_00-00-00-000000.mp4")
            with (
                patch.object(Path, "hardlink_to", side_effect=OSError("other device")),
                patch.object(
                    camera.shutil, "copyfile", side_effect=OSError("disk full")
                ),
                self.assertRaisesRegex(OSError, "disk full"),
            ):
                self.device.stop_recording()
        self.assertTrue(segment.exists())
        with patch.object(camera, "_copy"):
            self.assertEqual(
                self.device.export(), [self.home / "camera" / segment.name]
            )

    def test_buffered_tail_needs_stop_and_packet_evidence(self) -> None:
        part = self.segment("2026-01-02_00-00-00-000000.mp4", 23466)
        start = datetime(2026, 1, 2).astimezone().timestamp()
        stop = start + 22.357
        info = {
            "source": "live",
            "started": start - 0.126,
            "ended": stop,
            "sizes": {part.name: part.stat().st_size},
        }
        marker = self.home / ".camera.json"
        marker.write_text(json.dumps(info))
        os.utime(part, (stop, stop + 0.026))
        frames = ["#tb 0: 1/90000"]
        for i in range(704):
            pts = i * 3000 - int(i > 1)
            frames.append(f"0, {pts}, {pts}, 3000, 100, 0x1234")
        with (
            patch.object(camera, "_copy"),
            patch.object(camera.subprocess, "run") as probe,
        ):
            probe.return_value.stdout = "\n".join(frames)
            self.assertEqual(self.device.export(), [self.home / "camera" / part.name])
            for broken in (frames[:-1], frames[:8] + frames[9:], frames[:1]):
                probe.return_value.stdout = "\n".join(broken)
                with self.assertRaisesRegex(RuntimeError, "at stop"):
                    self.device.export()
            probe.reset_mock()
            for delta in (-0.4, 0.5):
                os.utime(part, (stop, stop + delta))
                with self.assertRaisesRegex(RuntimeError, "at stop"):
                    self.device.export()
            for end in (start + 22, start + 24):
                os.utime(part, (end, end + 0.026))
                marker.write_text(json.dumps({**info, "ended": end}))
                with self.assertRaisesRegex(RuntimeError, "at stop"):
                    self.device.export()
            probe.assert_not_called()

    def test_wall_clock_step_blocks_buffered_tail_on_retry(self) -> None:
        start = datetime(2026, 1, 2).astimezone().timestamp()
        with (
            patch.object(camera.time, "time", side_effect=[start, start + 1]),
            patch.object(camera.time, "monotonic_ns", side_effect=[0, 2_000_000_000]),
        ):
            self.device.start_recording()
            part = self.segment("2026-01-02_00-00-00-000000.mp4", 2000)
            os.utime(part, (start, start + 1.02))
            self.device.stop_recording()
        with (
            patch.object(camera, "_copy"),
            patch.object(camera, "_continuous_tail", return_value=True) as probe,
            self.assertRaisesRegex(RuntimeError, "at stop"),
        ):
            export_recording(self.home)
        probe.assert_not_called()

    def test_duration_mismatch_never_replaces_export(self) -> None:
        target = self.home / "out.mp4"
        target.write_bytes(b"old")
        with (
            patch.object(
                camera.subprocess,
                "run",
                return_value=Mock(stdout="out_time_us=200000\n"),
            ),
            self.assertRaises(RuntimeError),
        ):
            camera._copy(self.home / "raw", target, 1.0)  # pyright: ignore[reportPrivateUsage]
        self.assertEqual(target.read_bytes(), b"old")
