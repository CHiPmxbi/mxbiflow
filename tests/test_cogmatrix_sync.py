import json
import tempfile
import unittest
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from pathlib import Path
from types import SimpleNamespace, TracebackType
from typing import Any, Self
from unittest.mock import ANY, Mock, patch
from uuid import UUID

import httpx
from cogmatrix import (
    CodeVersion,
    ExperimentSessionStatus,
    SessionDataMismatch,
    SessionFileOutcome,
    UnregisteredDeviceError,
)
from pydantic import JsonValue
from test_session import make_session

from mxbiflow.cogsoma.archive.camera_recording import CameraVideo, ExportError
from mxbiflow.cogsoma.archive.cogmatrix_sync import CogMatrixSync, PendingRun
from mxbiflow.cogsoma.config.cogmote_config import CogmoteConfigError
from mxbiflow.cogsoma.dto.cogmatrix import CogMatrixSession
from mxbiflow.cogsoma.report.run_end import (
    END_SESSION,
    EXPORT_RECORDING,
    UPLOAD_RECORDING,
    UPLOAD_RESULTS,
    RunEnd,
)
from mxbiflow.core.path import set_base_path
from mxbiflow.infra.data_logger import DataLogger, DataLoggerType
from mxbiflow.models.session import Session

PROTOCOL = "44444444-4444-4444-8444-444444444444"
REPOSITORY = "55555555-5555-4555-8555-555555555555"
CONFIG: dict[str, JsonValue] = {
    "device": {"code": "mxbi3", "name": "mxbi3", "kind": "mxbi"},
    "animal": None,
    "experiment": {
        "protocol": {"id": PROTOCOL, "name": "Habituation"},
        "repository": {"id": REPOSITORY, "name": "Lab S3"},
        "subjects": [{"id": "a1", "name": "animal-1"}],
    },
    "operator": {"issuer": "https://id.example", "subject": "s-1", "name": "R"},
    "cogmatrix": {"url": "https://matrix.example/api/graphql"},
}
TRACKED: dict[str, JsonValue] = {
    **CONFIG,
    "experiment": {
        **CONFIG["experiment"],  # type: ignore[dict-item]
        "subjects": [{"id": "a1", "name": "animal-1", "progress": {"stage": "s"}}],
    },
}
COGMATRIX_SESSION = CogMatrixSession()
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

    def execute(self, query: str, variables: dict[str, Any]) -> dict[str, Any]:
        self._record("end_with_progress", {"query": query, **variables})
        return {}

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
            self.uploads.append({"name": name, "path": path})
        if self.mismatch & set(named):
            files = [
                SimpleNamespace(name=n, outcome=SessionFileOutcome.MISMATCH)
                for n in sorted(self.mismatch & set(named))
            ]
            raise SessionDataMismatch(SimpleNamespace(files=files))  # type: ignore[arg-type]


class CogMatrixSyncTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory()
        self.root = Path(self._temporary_directory.name)
        set_base_path(self.root)
        self.state = self.root / "state"
        self.fake = FakeCogMatrix()
        code = patch(
            "mxbiflow.cogsoma.archive.cogmatrix_sync.code_version", return_value=CODE
        )
        code.start()
        self.addCleanup(code.stop)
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

    def cogmatrix(self, config: dict[str, JsonValue] = CONFIG) -> CogMatrixSync:
        return CogMatrixSync(
            state_dir=self.state,
            client_factory=self.fake,  # type: ignore[arg-type]
            read_config=lambda: config,
        )

    def run_session(
        self,
        cogmatrix: CogMatrixSync,
        camera_video: CameraVideo | None = None,
        steps: RunEnd | None = None,
    ) -> Session:
        session = make_session()
        session.start(self.root / "data")
        cogmatrix.start(session, COGMATRIX_SESSION)
        session.set_current_animal("animal-1")
        DataLogger(session, animal="animal-1", stage="s", upload=True).save(
            {"trial": 1}
        )
        session.end()
        cogmatrix.finish(session, camera_video=camera_video, steps=steps)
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
        self.assertEqual(create["config"], CONFIG)
        self.assertEqual(create["code"], CODE)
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
                "names": ["animal-1-s-result.jsonl", "session.json"],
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

    def test_an_animal_that_is_not_a_subject_refuses_the_start(self) -> None:
        config: dict[str, JsonValue] = {
            **CONFIG,
            "experiment": {
                **CONFIG["experiment"],  # type: ignore[dict-item]
                "subjects": [{"id": "b2", "name": "Kiwi"}],
            },
        }
        session = make_session()
        session.start(self.root / "data")

        with self.assertRaisesRegex(CogmoteConfigError, "animal-1 not among.*Kiwi"):
            self.cogmatrix(config).start(session, COGMATRIX_SESSION)
        self.assertEqual(self.names(), [])

    def test_registers_as_uploader_when_the_run_starts(self) -> None:
        session = make_session()
        session.start(self.root / "data")
        self.cogmatrix().start(session, COGMATRIX_SESSION)

        self.assertEqual(self.names(), ["create", "upload_data"])
        self.assertEqual(self.data_calls()[0]["complete"], False)

    def test_an_offline_run_is_completed_at_the_next_start(self) -> None:
        self.fake.offline = True
        self.run_session(self.cogmatrix())

        self.assertEqual(self.names(), [])
        [run_dir] = list(self.state.iterdir())
        pending = PendingRun.model_validate_json((run_dir / "run.json").read_text())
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
        [run_dir] = list(self.state.iterdir())
        pending = PendingRun.model_validate_json((run_dir / "run.json").read_text())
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
        [run_dir] = list(self.state.iterdir())

        self.cogmatrix().retry_pending()

        self.assertEqual(
            self.names()[4:], ["upload_data", "upload_data"], "end is not repeated"
        )
        self.assertEqual(
            [u["name"] for u in self.fake.uploads],
            ["animal-1-s-result.jsonl", "session.json"],
        )
        self.assertFalse(run_dir.exists())

    def test_a_mismatch_keeps_the_run_and_its_camera_video(self) -> None:
        steps = self.steps(Mock())
        camera_video = self.camera_video()
        self.fake.mismatch = {"session.json"}

        self.run_session(self.cogmatrix(), camera_video, steps)

        [run_dir] = list(self.state.iterdir())
        self.assertTrue(camera_video.segments[0].is_file())
        _, results, _, _ = steps.steps
        self.assertEqual((results.state, results.retry), ("failed", True))
        self.assertIn("session.json", results.reason or "")

        self.fake.mismatch = set()  # someone invalidated the wrong asset
        self.cogmatrix().retry_pending()

        self.assertFalse(run_dir.exists())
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
        self.fake.arrived |= {"session.json", "animal-1-s-result.jsonl"}
        self.fake.fail = {"upload"}
        self.run_session(self.cogmatrix(), camera_video)
        [run_dir] = list(self.state.iterdir())
        record = PendingRun.model_validate_json((run_dir / "run.json").read_text())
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

        self.run_session(self.cogmatrix({**CONFIG, "experiment": None}), camera_video)

        self.assertTrue(camera_video.segments[0].is_file())

    def test_a_completed_run_records_progress_with_its_end_in_one_request(
        self,
    ) -> None:
        self.run_session(self.cogmatrix(TRACKED))

        self.assertEqual(
            self.names(),
            [
                "create",
                "upload_data",
                "end_with_progress",
                "upload_data",
                "upload_data",
            ],
        )
        request = self.fake.calls[2][1]
        self.assertIn("createDataAsset(input: $progress)", request["query"])
        self.assertIn("endExperimentSession(input: $end)", request["query"])
        self.assertEqual(
            request["progress"],
            {
                "eventId": str(UUID(int=7)),
                "name": "progress",
                "role": "progress",
                "mediaType": "application/json",
                "content": {"a1": {"stage": "vocalization_discriminate", "level": 2}},
            },
        )
        self.assertEqual(
            (request["end"]["id"], request["end"]["status"]),
            (str(UUID(int=7)), "completed"),
        )

    def test_unrecorded_progress_blocks_the_next_start_until_written(self) -> None:
        self.fake.fail.add("end_with_progress")
        self.run_session(self.cogmatrix(TRACKED))
        [run_dir] = self.state.iterdir()
        self.assertEqual(
            PendingRun.model_validate_json((run_dir / "run.json").read_text()).progress,
            {"a1": {"stage": "vocalization_discriminate", "level": 2}},
        )

        self.fake.offline = True
        with self.assertRaisesRegex(CogmoteConfigError, "stay blocked"):
            self.cogmatrix().record_pending_progress()
        self.assertEqual(list(self.state.iterdir()), [run_dir])

        self.fake.offline = False
        with self.assertRaisesRegex(CogmoteConfigError, "start again"):
            self.cogmatrix().record_pending_progress()
        self.assertEqual(self.names().count("end_with_progress"), 1)
        self.assertEqual(self.names()[-1], "end_with_progress")

        self.cogmatrix().record_pending_progress()
        self.cogmatrix().retry_pending()
        self.assertEqual(self.names().count("end_with_progress"), 1)
        self.assertEqual(list(self.state.iterdir()), [])

    def test_an_unreadable_record_refuses_the_start(self) -> None:
        run_dir = self.state / "broken"
        run_dir.mkdir(parents=True)
        (run_dir / "run.json").write_text("{not json", encoding="utf-8")

        with self.assertRaisesRegex(CogmoteConfigError, "cannot be read"):
            self.cogmatrix().record_pending_progress()
        self.assertEqual(list(self.state.iterdir()), [run_dir])

    def test_runs_without_unrecorded_progress_do_not_block_a_start(self) -> None:
        self.fake.offline = True
        self.run_session(self.cogmatrix())

        self.cogmatrix().record_pending_progress()

    def test_an_aborted_run_records_no_progress(self) -> None:
        cogmatrix = self.cogmatrix(TRACKED)
        session = make_session()
        session.start(self.root / "data")
        cogmatrix.start(session, COGMATRIX_SESSION)
        session.end()
        cogmatrix.finish(session, aborted=True)

        self.assertEqual(self.names()[2], "end")
        self.assertEqual(self.fake.calls[2][1].status, ExperimentSessionStatus.aborted)

    def test_aborted_runs_end_as_aborted(self) -> None:
        cogmatrix = self.cogmatrix()
        session = make_session()
        session.start(self.root / "data")
        cogmatrix.start(session, COGMATRIX_SESSION)
        session.end()
        cogmatrix.finish(session, aborted=True)

        end = self.fake.calls[2][1]
        self.assertEqual(end.status, ExperimentSessionStatus.aborted)

    def steps(self, client: Mock) -> RunEnd:
        return RunEnd(
            [END_SESSION, UPLOAD_RESULTS, EXPORT_RECORDING, UPLOAD_RECORDING],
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

    def test_a_run_that_never_ended_is_ended_as_aborted_at_the_next_start(self) -> None:
        session = make_session()
        session.start(self.root / "data")
        self.cogmatrix().start(session, COGMATRIX_SESSION)
        session.set_current_animal("animal-1")
        DataLogger(session, animal="animal-1", stage="s", upload=True).save(
            {"trial": 1}
        )
        # The process dies here; the next start completes the run.

        self.cogmatrix().retry_pending()

        self.assertEqual(
            self.names(), ["create", "upload_data", "end", "upload_data", "upload_data"]
        )
        end = self.fake.calls[2][1]
        self.assertEqual(end.status, ExperimentSessionStatus.aborted)
        assert session.start_at is not None
        self.assertGreaterEqual(end.ended_at, session.start_at.replace(microsecond=0))
        self.assertEqual(self.data_calls()[1]["names"], ["animal-1-s-result.jsonl"])
        self.assertEqual(list(self.state.iterdir()), [])

    def test_a_run_that_died_before_any_result_ends_after_its_start(self) -> None:
        session = make_session()
        session.start(self.root / "data")
        self.cogmatrix().start(session, COGMATRIX_SESSION)
        # The process dies before any trial; the next start ends it as aborted.

        self.cogmatrix().retry_pending()

        self.assertEqual(
            self.names(), ["create", "upload_data", "end", "upload_data", "upload_data"]
        )
        self.assertEqual(self.data_calls()[-1]["complete"], True)
        end = self.fake.calls[2][1]
        self.assertEqual(end.status, ExperimentSessionStatus.aborted)
        create = self.fake.calls[0][1]
        self.assertGreater(end.ended_at, create["started_at"])
        self.assertEqual(list(self.state.iterdir()), [])

    def named_file(self, session: Session, name: str = "fit.csv") -> Path:
        """A file the experiment wrote in the stage directory of animal-1, and named."""
        path = session.absolute_animal_data_path("animal-1") / "s" / name
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text("a,b\n", encoding="utf-8")
        session.add_upload(path)
        return path

    def run_named(self, cogmatrix: CogMatrixSync) -> Path:
        session = make_session()
        session.start(self.root / "data")
        cogmatrix.start(session, COGMATRIX_SESSION)
        path = self.named_file(session)
        session.end()
        cogmatrix.finish(session)
        return path

    def test_a_named_file_uploads_with_the_results(self) -> None:
        path = self.run_named(self.cogmatrix())

        self.assertEqual(
            {u["name"]: u["path"] for u in self.fake.uploads},
            {"animal-1-s-fit.csv": path, "session.json": ANY},
        )
        self.assertEqual(self.data_calls()[1]["complete"], False)
        self.assertEqual(list(self.state.iterdir()), [])

    def test_a_file_named_before_cogmatrix_started_is_kept(self) -> None:
        session = make_session()
        session.start(self.root / "data")
        self.named_file(session)

        self.cogmatrix().start(session, COGMATRIX_SESSION)

        [run_dir] = list(self.state.iterdir())
        self.assertIn(
            "animal-1-s-fit.csv",
            json.loads((run_dir / "run.json").read_text())["named_files"],
        )

    def test_a_retry_uploads_the_named_file(self) -> None:
        self.fake.fail = {"upload"}
        path = self.run_named(self.cogmatrix())
        self.assertEqual(self.fake.uploads, [])

        self.cogmatrix().retry_pending()

        self.assertIn(
            ("animal-1-s-fit.csv", path),
            [(u["name"], u["path"]) for u in self.fake.uploads],
        )
        self.assertEqual(list(self.state.iterdir()), [])

    def test_a_crashed_run_uploads_its_named_files(self) -> None:
        session = make_session()
        session.start(self.root / "data")
        self.cogmatrix().start(session, COGMATRIX_SESSION)
        path = self.named_file(session)
        # The process dies here; there is no result.jsonl, only the named file.

        self.cogmatrix().retry_pending()

        self.assertEqual(
            [(u["name"], u["path"]) for u in self.fake.uploads],
            [("animal-1-s-fit.csv", path)],
        )
        end = next(value for name, value in self.fake.calls if name == "end")
        self.assertEqual(end.status, ExperimentSessionStatus.aborted)
        self.assertEqual(list(self.state.iterdir()), [])

    def test_a_named_file_gone_at_upload_does_not_fail_the_others(self) -> None:
        session = make_session()
        session.start(self.root / "data")
        cogmatrix = self.cogmatrix()
        cogmatrix.start(session, COGMATRIX_SESSION)
        self.named_file(session).unlink()
        kept = self.named_file(session, "kept.csv")
        session.end()

        with self.assertLogs("mxbiflow", "WARNING") as logs:
            cogmatrix.finish(session)

        self.assertIn("is gone", "".join(logs.output))
        self.assertIn(kept, [u["path"] for u in self.fake.uploads])
        self.assertNotIn("animal-1-s-fit.csv", [u["name"] for u in self.fake.uploads])
        self.assertEqual(list(self.state.iterdir()), [])

    def test_a_data_logger_uploads_its_file_with_any_name_and_type(self) -> None:
        for name, kind, asset in [
            ("trials", DataLoggerType.CSV, "animal-1-s-trials.csv"),
            ("summary", DataLoggerType.JSON, "animal-1-s-summary.json"),
            ("result", DataLoggerType.JSONL, "animal-1-s-result.jsonl"),
        ]:
            with self.subTest(asset):
                self.fake.uploads.clear()
                self.fake.arrived.clear()
                session = make_session()
                session.start(self.root / "data")
                cogmatrix = self.cogmatrix()
                cogmatrix.start(session, COGMATRIX_SESSION)
                logger = DataLogger(
                    session,
                    animal="animal-1",
                    stage="s",
                    filename=name,
                    type=kind,
                    upload=True,
                )
                logger.save({"trial": 1})
                logger.save({"trial": 2})
                session.end()

                cogmatrix.finish(session)

                self.assertEqual(
                    sorted(u["name"] for u in self.fake.uploads),
                    sorted([asset, "session.json"]),
                )

    def test_a_data_logger_without_upload_stays_on_the_rig(self) -> None:
        session = make_session()
        session.start(self.root / "data")
        cogmatrix = self.cogmatrix()
        cogmatrix.start(session, COGMATRIX_SESSION)
        DataLogger(session, animal="animal-1", stage="s").save({"trial": 1})
        session.end()

        cogmatrix.finish(session)

        self.assertEqual([u["name"] for u in self.fake.uploads], ["session.json"])

    def test_uploading_without_a_cogmatrix_session_is_an_error(self) -> None:
        session = make_session(uploads_results=False)
        session.start(self.root / "data")

        with self.assertRaisesRegex(RuntimeError, "declare a CogMatrix session"):
            DataLogger(session, animal="animal-1", stage="s", upload=True)

    def test_without_an_experiment_config_nothing_is_recorded(self) -> None:
        config = {**CONFIG, "experiment": None}
        self.run_session(self.cogmatrix(config))

        self.assertEqual(self.names(), [])
        self.assertFalse(self.state.exists())

    def test_the_snapshot_is_the_session_at_the_end(self) -> None:
        self.fake.fail = {"upload"}
        session = self.run_session(self.cogmatrix())

        [run_dir] = list(self.state.iterdir())
        snapshot = json.loads((run_dir / "session.json").read_text())
        self.assertEqual(snapshot, json.loads(json.dumps(session.snapshot())))


if __name__ == "__main__":
    unittest.main()
