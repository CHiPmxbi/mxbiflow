import json
import unittest
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace, TracebackType
from typing import Any, Self
from unittest.mock import Mock, patch
from uuid import UUID

import httpx
from cogmatrix import (
    CodeVersion,
    ExperimentSessionStatus,
    SessionDataMismatch,
    SessionFileOutcome,
    UnregisteredDeviceError,
)
from cogmatrix.resources.sessions import config_operator, device_subjects
from test_session import make_session

from mxbiflow.cogsoma.archive.camera_recording import CameraVideo, ExportError
from mxbiflow.cogsoma.archive.cogmatrix_sync import (
    CogMatrixSync,
    UploadRecord,
    files_by_asset,
)
from mxbiflow.cogsoma.config.cogmote_config import (
    CogMatrixTarget,
)
from mxbiflow.cogsoma.dto.remote import OperatorIdentity
from mxbiflow.cogsoma.report.run_end import (
    RunEnd,
    RunEndStep,
)
from mxbiflow.core.path import set_base_path
from mxbiflow.infra.data_logger import (
    DataLogger,
)
from mxbiflow.models.session import Session

PROTOCOL = "44444444-4444-4444-8444-444444444444"
REPOSITORY = "55555555-5555-4555-8555-555555555555"
SUBJECT = "66666666-6666-4666-8666-666666666666"
TARGET = CogMatrixTarget(
    url="https://matrix.example/api/graphql",
    operator=OperatorIdentity(issuer="https://id.example", subject="s-1"),
    protocol_id=UUID(PROTOCOL),
    repository_id=UUID(REPOSITORY),
    subject_ids=(UUID(SUBJECT),),
)
SUBJECT_CONFIGS = {"a1": {"stage": "s", "level": 2, "stages": {"s": {"p1": 0.4}}}}
TITLE = "rig-3 session 1"
CODE = CodeVersion(
    repository="https://git.example/task.git", revision="0" * 40, dirty=False
)


class FakeCogMatrix:
    """Records calls; `fail` names the calls that raise once, `offline` fails all.

    ``upload_data`` keeps what the session has, so a repeated call uploads only
    the rest; ``uploads`` lists every file it sent. ``mismatch`` names assets
    CogMatrix holds with other content.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.fail: set[str] = set()
        self.offline = False
        self.endpoints: list[str] = []
        self.sessions = self
        self.arrived: set[str] = set()
        self.mismatch: set[str] = set()
        self.uploads: list[dict[str, Any]] = []

    def __call__(self, endpoint: str, storage: Any = None) -> Self:
        self.storage = storage
        self.endpoints.append(endpoint)
        return self

    def __enter__(self) -> Self:
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        pass

    def _record(self, name: str, value: Any) -> None:
        if self.offline:
            raise ConnectionError("CogMatrix is unreachable")
        if name in self.fail:
            self.fail.discard(name)
            raise ConnectionError(f"{name} failed")
        self.calls.append((name, value))

    def create_from_device(self, config: Any, **kwargs: Any) -> Any:
        self._record("create", {"config": config, **kwargs})
        return type("Created", (), {"id": UUID(int=7)})()

    def end(self, input: Any) -> None:
        self._record("end", input)

    def upload_data(
        self,
        session_id: UUID,
        files: Any,
        *,
        repository_id: UUID | None = None,
        complete: bool = True,
    ) -> None:
        named: dict[str, Path] = dict(files)
        self._record(
            "upload_data",
            {
                "session_id": session_id,
                "names": list(named),
                "repository_id": repository_id,
                "complete": complete,
            },
        )
        for name, path in named.items():
            if name in self.arrived or name in self.mismatch:
                continue
            if "upload" in self.fail:
                self.fail.discard("upload")
                raise ConnectionError("upload failed")
            # Sends the file in one storage PUT, as small CogMatrix uploads do.
            request = httpx.Request(
                "PUT", "https://s3.example/x", content=path.read_bytes()
            )
            for hook in self.storage.event_hooks["response"]:
                hook(httpx.Response(200, request=request))
            self.arrived.add(name)
            self.uploads.append(
                {"name": name, "path": path, "content": Path(path).read_bytes()}
            )
        if self.mismatch & set(named):
            files = [
                SimpleNamespace(name=n, outcome=SessionFileOutcome.MISMATCH)
                for n in sorted(self.mismatch & set(named))
            ]
            raise SessionDataMismatch(SimpleNamespace(files=files))  # type: ignore[arg-type]


class CogMatrixSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary_directory = TemporaryDirectory()
        self.root = Path(self._temporary_directory.name)
        set_base_path(self.root)
        self.state = self.root / "state"
        self.fake = FakeCogMatrix()
        code = patch(
            "mxbiflow.cogsoma.archive.cogmatrix_sync.code_version", return_value=CODE
        )
        code.start()
        self.addCleanup(code.stop)
        notify = patch("mxbiflow.cogsoma.archive.cogmatrix_sync.notify")
        self.notify = notify.start()
        self.addCleanup(notify.stop)
        self.exports = 0
        self.export_error: Exception | None = None
        export = patch(
            "mxbiflow.cogsoma.archive.cogmatrix_sync.export_recording",
            side_effect=self.export,
        )
        export.start()
        self.addCleanup(export.stop)

    def tearDown(self) -> None:
        self._temporary_directory.cleanup()

    def cogmatrix(self) -> CogMatrixSync:
        return CogMatrixSync(
            records_dir=self.state,
            client_factory=self.fake,  # type: ignore[arg-type]
        )

    def run_session(
        self,
        cogmatrix: CogMatrixSync,
        camera_video: CameraVideo | None = None,
        steps: RunEnd | None = None,
        subject_configs: dict[str, Any] | None = None,
    ) -> Session:
        session = make_session()
        session.start(self.root / "data")
        cogmatrix.start(session, target=TARGET, title=TITLE)
        session.set_current_animal("animal-1")
        DataLogger(session, animal="animal-1", stage="s", name="result").save(
            {"trial": 1}
        )
        session.end()
        cogmatrix.finish(
            session,
            files=files_by_asset(
                session,
                [
                    session.animal_data_path("animal-1") / "s" / "result.jsonl",
                    session.snapshot_path,
                ],
            ),
            camera_video=camera_video,
            subject_configs=subject_configs,
            steps=steps,
        )
        return session

    def camera_video(self) -> CameraVideo:
        segment = self.root / "2026-10-27_09-00-00-000000.mp4"
        segment.write_bytes(b"fmp4")
        return CameraVideo(
            segments=[segment],
            stopped=datetime.now(UTC),
            trials=[],
            capture_latency=timedelta(),
        )

    def export(
        self,
        _recorded: CameraVideo,
        directory: Path,
        on_bytes: Callable[[int], None] = lambda _: None,
    ) -> None:
        self.exports += 1
        if self.export_error is not None:
            raise self.export_error
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "2026-10-27_09-00-00-000000.mp4").write_bytes(b"x" * 1000)
        (directory / "2026-10-27_09-00-00-000000.vtt").write_bytes(b"x")
        on_bytes(1000)

    def names(self) -> list[str]:
        return [name for name, _ in self.fake.calls]

    def data_calls(self) -> list[dict[str, Any]]:
        return [value for name, value in self.fake.calls if name == "upload_data"]

    def test_records_a_run_and_forgets_it(self) -> None:
        self.run_session(self.cogmatrix())

        self.assertEqual(
            self.names(), ["create", "upload_data", "end", "upload_data", "upload_data"]
        )
        create = self.fake.calls[0][1]
        self.assertEqual(create["protocol_id"], UUID(PROTOCOL))
        # What the CogMatrix client reads of a device configuration.
        self.assertEqual(
            [str(id) for id in device_subjects(create["config"])], [SUBJECT]
        )
        operator = config_operator(create["config"])
        self.assertEqual(
            (operator.issuer, operator.subject), ("https://id.example", "s-1")
        )
        self.assertEqual((create["code"], create["title"]), (CODE, TITLE))
        self.assertEqual(self.fake.endpoints[0], "https://matrix.example/api/graphql")
        end = self.fake.calls[2][1]
        self.assertEqual(
            (end.id, end.status), (UUID(int=7), ExperimentSessionStatus.completed)
        )
        register, results, recordings = self.data_calls()
        self.assertEqual(
            register,
            {
                "session_id": UUID(int=7),
                "names": [],
                "repository_id": None,
                "complete": False,
            },
        )
        self.assertEqual(
            results,
            {
                "session_id": UUID(int=7),
                "names": ["animal-1/s/result.jsonl", "session.json"],
                "repository_id": UUID(REPOSITORY),
                "complete": False,
            },
        )
        self.assertEqual((recordings["names"], recordings["complete"]), ([], True))
        self.assertEqual(
            [Path(u["path"]).name for u in self.fake.uploads],
            ["result.jsonl", "session.json"],
        )
        self.assertEqual(list(self.state.iterdir()), [])

    def test_registers_as_uploader_when_the_run_starts(self) -> None:
        session = make_session()
        session.start(self.root / "data")
        self.cogmatrix().start(session, target=TARGET, title=TITLE)

        self.assertEqual(self.names(), ["create", "upload_data"])
        self.assertEqual(self.data_calls()[0]["complete"], False)

    def test_an_offline_run_is_completed_at_the_next_start(self) -> None:
        self.fake.offline = True
        self.run_session(self.cogmatrix())

        self.assertEqual(self.names(), [])
        [record_dir] = list(self.state.iterdir())
        pending = UploadRecord.model_validate_json(
            (record_dir / "run.json").read_text()
        )
        self.assertIsNone(pending.session_id)
        self.assertIsNotNone(pending.ended_at)

        self.fake.offline = False
        self.cogmatrix().retry_pending()

        self.assertEqual(
            self.names(), ["create", "upload_data", "end", "upload_data", "upload_data"]
        )
        self.assertEqual(len(self.fake.uploads), 2)
        self.assertEqual(list(self.state.iterdir()), [])

    def test_an_unregistered_rig_logs_its_code_and_retries_at_the_next_start(
        self,
    ) -> None:
        def unregistered(config: Any, **kwargs: Any) -> Any:
            raise UnregisteredDeviceError(
                [{"message": "No device has the code mxbi-01."}], None, None
            )

        with (
            patch.object(self.fake, "create_from_device", unregistered),
            self.assertLogs("mxbiflow", "ERROR") as logs,
        ):
            self.run_session(self.cogmatrix())

        self.assertIn("No device has the code mxbi-01.", "\n".join(logs.output))
        [record_dir] = list(self.state.iterdir())
        pending = UploadRecord.model_validate_json(
            (record_dir / "run.json").read_text()
        )
        self.assertIsNone(pending.session_id)

        self.cogmatrix().retry_pending()

        self.assertEqual(
            self.names(), ["create", "upload_data", "end", "upload_data", "upload_data"]
        )
        self.assertEqual(list(self.state.iterdir()), [])

    def test_failed_uploads_are_retried_without_repeating_done_steps(self) -> None:
        self.fake.fail = {"upload"}
        self.run_session(self.cogmatrix())

        self.assertEqual(self.names(), ["create", "upload_data", "end", "upload_data"])
        self.assertEqual(self.fake.uploads, [])
        [record_dir] = list(self.state.iterdir())

        self.cogmatrix().retry_pending()

        self.assertEqual(
            self.names()[4:], ["upload_data", "upload_data"], "end is not repeated"
        )
        self.assertEqual(
            [u["name"] for u in self.fake.uploads],
            ["animal-1/s/result.jsonl", "session.json"],
        )
        self.assertFalse(record_dir.exists())

    def test_a_mismatch_keeps_the_run_and_its_camera_video(self) -> None:
        steps = self.steps(Mock())
        camera_video = self.camera_video()
        self.fake.mismatch = {"session.json"}

        self.run_session(self.cogmatrix(), camera_video, steps)

        [record_dir] = list(self.state.iterdir())
        self.assertTrue(camera_video.segments[0].is_file())
        _, results, _, _ = steps.steps
        self.assertEqual((results.state, results.retry), ("failed", True))
        self.assertIn("session.json", results.reason or "")

        self.fake.mismatch = set()  # someone invalidated the wrong asset
        self.cogmatrix().retry_pending()

        self.assertFalse(record_dir.exists())
        self.assertFalse(camera_video.segments[0].exists())

    def test_the_exports_are_uploaded_last_and_the_segments_deleted(self) -> None:
        camera_video = self.camera_video()
        self.fake.fail = {"upload"}
        self.run_session(self.cogmatrix(), camera_video)

        self.assertTrue(camera_video.segments[0].is_file())

        self.cogmatrix().retry_pending()

        self.assertEqual(
            [u["name"] for u in self.fake.uploads[2:]],
            [
                "camera-2026-10-27_09-00-00-000000.mp4",
                "camera-2026-10-27_09-00-00-000000.vtt",
            ],
        )
        self.assertFalse(camera_video.segments[0].exists())
        self.assertEqual(list(self.state.iterdir()), [])

    def test_a_failed_export_keeps_the_segments_and_retries_at_the_next_start(
        self,
    ) -> None:
        steps = self.steps(Mock())
        camera_video = self.camera_video()
        self.export_error = ExportError("playback is off")

        self.run_session(self.cogmatrix(), camera_video, steps)

        _, results, export, upload = steps.steps
        self.assertEqual(results.state, "done")
        self.assertEqual(
            (export.state, export.reason, export.retry),
            ("failed", "playback is off", True),
        )
        self.assertEqual(upload.state, "failed")
        self.assertTrue(camera_video.segments[0].is_file())
        self.assertEqual(len(self.fake.uploads), 2)  # nothing of the fMP4
        self.assertFalse(self.data_calls()[-1]["complete"])

        self.export_error = None
        self.cogmatrix().retry_pending()

        self.assertEqual(len(self.fake.uploads), 4)
        self.assertFalse(camera_video.segments[0].exists())
        self.assertEqual(list(self.state.iterdir()), [])

    def test_a_crash_between_export_and_upload_only_uploads_next_time(self) -> None:
        camera_video = self.camera_video()
        self.fake.arrived |= {"session.json", "animal-1/s/result.jsonl"}
        self.fake.fail = {"upload"}
        self.run_session(self.cogmatrix(), camera_video)
        [record_dir] = list(self.state.iterdir())
        record = UploadRecord.model_validate_json((record_dir / "run.json").read_text())
        self.assertTrue(record.exported)
        assert record.camera_video is not None
        self.assertEqual(record.camera_video.segments, camera_video.segments)
        self.export_error = ExportError("MediaMTX is down now")

        self.cogmatrix().retry_pending()

        self.assertEqual(self.exports, 1)
        self.assertEqual(list(self.state.iterdir()), [])

    def test_a_camera_video_removed_by_retention_is_skipped(self) -> None:
        camera_video = self.camera_video()
        camera_video.segments[0].unlink()

        self.run_session(self.cogmatrix(), camera_video)

        self.assertEqual(list(self.state.iterdir()), [])

    def test_camera_video_of_a_run_not_in_cogmatrix_is_kept(self) -> None:
        camera_video = self.camera_video()

        session = make_session()
        session.start(self.root / "data")
        session.end()

        self.cogmatrix().finish(session, files={}, camera_video=camera_video)

        self.assertEqual(self.names(), [])
        self.assertTrue(camera_video.segments[0].is_file())

    def test_a_completed_run_uploads_the_configurations_it_wrote_back(
        self,
    ) -> None:
        self.run_session(self.cogmatrix(), subject_configs=SUBJECT_CONFIGS)

        results = self.data_calls()[1]
        self.assertEqual(
            results["names"],
            ["animal-1/s/result.jsonl", "session.json", "subject-configs.json"],
        )
        [uploaded] = [
            u
            for u in self.fake.uploads
            if Path(u["path"]).name == "subject-configs.json"
        ]
        self.assertEqual(json.loads(uploaded["content"]), SUBJECT_CONFIGS)

    def test_an_aborted_run_ends_and_uploads_nothing(self) -> None:
        cogmatrix = self.cogmatrix()
        session = make_session()
        session.start(self.root / "data")
        cogmatrix.start(session, target=TARGET, title=TITLE)
        DataLogger(session, animal="animal-1", stage="s", name="result").save({"t": 1})
        session.end()
        steps = self.steps(Mock())
        cogmatrix.abort(session, steps=steps)

        # Its list stays open, so CogMatrix does not take the data as complete.
        self.assertEqual(self.names(), ["create", "upload_data", "end"])
        self.assertFalse(self.data_calls()[0]["complete"])
        self.assertEqual(self.fake.calls[2][1].status, ExperimentSessionStatus.aborted)
        self.assertEqual(steps.steps[0].state, "done")
        self.assertEqual(list(self.state.iterdir()), [])
        self.notify.assert_not_called()  # the crash report tells them

    def test_an_aborted_run_offline_ends_at_the_next_start(self) -> None:
        self.fake.offline = True
        cogmatrix = self.cogmatrix()
        session = make_session()
        session.start(self.root / "data")
        cogmatrix.start(session, target=TARGET, title=TITLE)
        session.end()
        cogmatrix.abort(session)
        self.fake.offline = False

        self.cogmatrix().retry_pending()

        self.assertEqual(self.names(), ["create", "upload_data", "end"])
        self.assertEqual(self.fake.calls[2][1].status, ExperimentSessionStatus.aborted)
        self.notify.assert_not_called()

    def steps(self, client: Mock) -> RunEnd:
        return RunEnd(
            [
                RunEndStep.END_SESSION,
                RunEndStep.UPLOAD_RESULTS,
                RunEndStep.EXPORT_RECORDING,
                RunEndStep.UPLOAD_RECORDING,
            ],
            client=client,
        )

    def test_finish_reports_each_step(self) -> None:
        client = Mock()
        steps = self.steps(client)
        self.run_session(self.cogmatrix(), self.camera_video(), steps)

        end, results, export, upload = steps.steps
        self.assertEqual(end.state, "done")
        self.assertEqual(
            end.url, f"https://matrix.example/sessions?session={UUID(int=7)}"
        )
        self.assertEqual((results.state, results.done, results.total), ("done", 2, 2))
        self.assertEqual(
            (export.state, export.done, export.total, export.unit),
            ("done", 1000, 4, "bytes"),
        )
        self.assertEqual(
            (upload.state, upload.done, upload.total, upload.unit),
            ("done", 1001, 1001, "bytes"),
        )
        sent = [call.kwargs for call in client.patch_status.call_args_list]
        self.assertEqual(sent[0]["state"], "finishing")
        self.assertEqual(sent[-1]["steps"][-1].state, "done")

    def test_a_failed_upload_fails_the_steps_left_for_the_next_start(self) -> None:
        steps = self.steps(Mock())
        self.fake.fail = {"upload"}

        self.run_session(self.cogmatrix(), self.camera_video(), steps)

        end, results, export, upload = steps.steps
        self.assertEqual(end.state, "done")
        self.assertEqual(
            (results.state, results.reason, results.retry),
            ("failed", "upload failed", True),
        )
        self.assertEqual((export.state, upload.state), ("failed", "failed"))

    def test_a_run_that_never_ended_is_aborted_and_told_at_the_next_start(
        self,
    ) -> None:
        session = make_session()
        session.start(self.root / "data")
        self.cogmatrix().start(session, target=TARGET, title=TITLE)
        session.set_current_animal("animal-1")
        logger = DataLogger(session, animal="animal-1", stage="s", name="result")
        logger.save({"trial": 1})
        # The process dies here.

        self.cogmatrix().retry_pending()

        self.assertEqual(self.names(), ["create", "upload_data", "end"])
        end = self.fake.calls[2][1]
        self.assertEqual(end.status, ExperimentSessionStatus.aborted)
        assert session.start_at is not None
        self.assertGreaterEqual(end.ended_at, session.start_at.replace(microsecond=0))
        self.assertEqual(self.fake.uploads, [])
        self.assertTrue(logger.path.is_file())
        self.assertEqual(list(self.state.iterdir()), [])
        self.notify.assert_called_once()
        title, body = self.notify.call_args.args
        self.assertIn(TITLE, title)
        self.assertIn(str(session.absolute_data_path), body)

    def test_an_interrupted_run_waits_until_someone_can_be_told(self) -> None:
        session = make_session()
        session.start(self.root / "data")
        self.cogmatrix().start(session, target=TARGET, title=TITLE)
        self.notify.side_effect = ConnectionError("no cogmoteGO")

        with self.assertLogs("mxbiflow", "WARNING"):
            self.cogmatrix().retry_pending()
        self.assertEqual(self.names(), ["create", "upload_data"])

        self.notify.side_effect = None
        self.cogmatrix().retry_pending()

        self.assertEqual(self.names()[2:], ["end"])
        self.assertEqual(self.notify.call_count, 2)

    def test_a_run_that_died_at_once_ends_after_its_start(self) -> None:
        session = make_session()
        session.start(self.root / "data")
        self.cogmatrix().start(session, target=TARGET, title=TITLE)

        self.cogmatrix().retry_pending()

        self.assertGreater(
            self.fake.calls[2][1].ended_at, self.fake.calls[0][1]["started_at"]
        )

    def test_a_record_in_another_format_is_kept_and_not_completed(self) -> None:
        self.fake.fail = {"upload"}
        self.run_session(self.cogmatrix())
        [record_dir] = list(self.state.iterdir())
        path = record_dir / "run.json"
        record = json.loads(path.read_text())
        record["run_files"] = record.pop("files")
        path.write_text(json.dumps(record))
        self.fake.fail = set()
        calls = len(self.fake.calls)

        with self.assertLogs("mxbiflow", "WARNING") as logs:
            self.cogmatrix().retry_pending()

        self.assertIn("unreadable CogMatrix record", "".join(logs.output))
        self.assertEqual(len(self.fake.calls), calls)
        self.assertTrue(path.is_file())


class FilesByAssetTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.session = make_session()
        self.session.start(Path(directory.name) / "data")

    def write(self, path: Path) -> Path:
        assert self.session.data_root is not None
        file = self.session.data_root / path
        file.parent.mkdir(parents=True, exist_ok=True)
        file.write_bytes(b"x")
        return file

    def test_assets_are_named_without_the_date_and_number(self) -> None:
        stage = self.session.animal_data_path("animal-1") / "s"
        photos = self.session.screenshot_data_path
        result = self.write(stage / "result.jsonl")
        self.write(stage / "notes.jsonl")  # not listed
        first = self.write(photos / "a.png")
        second = self.write(photos / "late" / "b.png")

        files = files_by_asset(
            self.session,
            [self.session.snapshot_path, stage / "result.jsonl", photos],
        )

        assert self.session.data_root is not None
        self.assertEqual(
            files,
            {
                "session.json": self.session.data_root / self.session.snapshot_path,
                "animal-1/s/result.jsonl": result,
                "screenshot/a.png": first,
                "screenshot/late/b.png": second,
            },
        )

    def test_what_was_not_written_is_skipped_and_logged(self) -> None:
        missing = self.session.animal_data_path("animal-1") / "s" / "result.jsonl"

        with self.assertLogs("mxbiflow", "INFO") as logs:
            self.assertEqual(files_by_asset(self.session, [missing]), {})

        self.assertIn(str(missing), "".join(logs.output))

    def test_a_path_outside_the_run_is_refused(self) -> None:
        assert self.session.absolute_data_path is not None
        for path in (
            Path("result.jsonl"),
            Path("animal-1/20000101/1/s/result.jsonl"),
            self.session.absolute_data_path,
        ):
            with self.subTest(path=path), self.assertRaisesRegex(ValueError, "not in"):
                files_by_asset(self.session, [path])


if __name__ == "__main__":
    unittest.main()
