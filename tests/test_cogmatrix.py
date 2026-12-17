import io
import json
import unittest
from collections.abc import Callable
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread, current_thread, main_thread
from types import SimpleNamespace, TracebackType
from typing import Any, Self
from unittest.mock import patch
from uuid import UUID

import httpx
import stamina
from cogmatrix import (
    CodeVersion,
    ExperimentSessionStatus,
    GraphQLError,
    SessionDataMismatch,
    SessionFileOutcome,
    TransportError,
    UnregisteredDeviceError,
)
from cogmatrix.resources.sessions import config_operator, device_subjects
from test_session import make_session

from mxbiflow.cogsoma.camera.export import ExportError
from mxbiflow.cogsoma.camera.mediamtx import CameraVideo
from mxbiflow.cogsoma.cogmatrix.recorded_run import (
    RecordedRun,
    UploadRecord,
    get_cogmatrix_state_path,
)
from mxbiflow.cogsoma.cogmatrix.service import CogMatrix
from mxbiflow.cogsoma.cogmatrix.upload_command import list_runs, upload_run
from mxbiflow.cogsoma.dto.remote import (
    CogMatrixConfig,
    OperatorIdentity,
    RecordRef,
)
from mxbiflow.core.path import set_base_path
from mxbiflow.infra.data_logger import (
    DataLogger,
)
from mxbiflow.infra.progress import Progress
from mxbiflow.models.session import Session

PROTOCOL = "44444444-4444-4444-8444-444444444444"
REPOSITORY = "55555555-5555-4555-8555-555555555555"
SUBJECT = "66666666-6666-4666-8666-666666666666"
CONFIG = CogMatrixConfig(
    url="https://matrix.example/api/graphql",
    operator=OperatorIdentity(issuer="https://id.example", subject="s-1"),
    protocol=RecordRef(id=PROTOCOL),
    repository=RecordRef(id=REPOSITORY),
)
TITLE = "rig-3 session 1"
CODE = CodeVersion(
    repository="https://git.example/task.git", revision="0" * 40, dirty=False
)


class FakeCogMatrix:
    """Records calls; `fail` names the calls the network drops once, `offline` fails all.

    ``refuse`` names the calls CogMatrix refuses, and ``lose_answer`` those that
    succeed once without the client learning it.

    ``upload_data`` keeps what the session has, so a repeated call uploads only
    the rest; ``uploads`` lists every file it sent. ``mismatch`` names assets
    CogMatrix holds with other content.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, Any]] = []
        self.fail: set[str] = set()
        self.refuse: set[str] = set()
        self.lose_answer: set[str] = set()
        self.tries = 0
        self.ended = False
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
        self.tries += 1
        if self.offline:
            raise TransportError("offline") from httpx.ConnectError("offline")
        if name in self.refuse:
            raise GraphQLError([{"message": f"{name} refused"}], None, None)
        if name in self.fail:
            self.fail.discard(name)
            raise TransportError(f"{name} failed") from httpx.ConnectError("down")
        self.calls.append((name, value))
        if name in self.lose_answer:
            self.lose_answer.discard(name)
            self.ended = self.ended or name == "end"
            raise TransportError("no answer") from httpx.ReadTimeout("no answer")

    def create_from_device(self, config: Any, **kwargs: Any) -> Any:
        self._record("create", {"config": config, **kwargs})
        return type("Created", (), {"id": UUID(int=7)})()

    def end(self, input: Any) -> None:
        if self.ended:
            error = {"message": "ended", "extensions": {"code": "CONFLICT"}}
            raise GraphQLError([error], None, None)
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
                raise TransportError("upload failed")
            if "upload" in self.refuse:
                raise GraphQLError([{"message": "upload refused"}], None, None)
            # Sends the file in one storage PUT, as small CogMatrix uploads do.
            request = httpx.Request(
                "PUT", "https://s3.example/x", content=path.read_bytes()
            )
            # The client sends the parts of a large file from threads of its own.
            for hook in self.storage.event_hooks["response"]:
                part = Thread(target=hook, args=[httpx.Response(200, request=request)])
                part.start()
                part.join()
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


class CogMatrixTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary_directory = TemporaryDirectory()
        self.root = Path(self._temporary_directory.name)
        set_base_path(self.root)
        self.state = get_cogmatrix_state_path()
        self.fake = FakeCogMatrix()
        self.steps = Progress()
        self.patch("code_version", return_value=CODE)
        self.patch("cogmote_client", self.fake)
        self.patch("finishing", return_value=SimpleNamespace(progress=self.steps))
        self.notify = self.patch("notify")
        waits = stamina.set_testing(True, attempts=10, cap=True)
        waits.__enter__()
        self.addCleanup(waits.__exit__, None, None, None)
        self.exports = 0
        self.export_error: Exception | None = None
        export = patch(
            "mxbiflow.cogsoma.camera.export.export_recording",
            side_effect=self.export,
        )
        export.start()
        self.addCleanup(export.stop)

    def tearDown(self) -> None:
        self._temporary_directory.cleanup()

    def patch(self, name: str, *args: Any, **kwargs: Any) -> Any:
        patcher = patch(f"mxbiflow.cogsoma.cogmatrix.service.{name}", *args, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def start(self, number: int = 0) -> tuple[Session, CogMatrix]:
        session = make_session(id=SUBJECT)
        session.state.session_id = number
        session.start(self.root / "data")
        cogmatrix = CogMatrix(session, CONFIG, title=TITLE)
        self.addCleanup(self.die, cogmatrix)
        return session, cogmatrix

    def die(self, cogmatrix: CogMatrix) -> None:
        """The process ends: the system releases the lock of its run."""
        cogmatrix._run.release()  # pyright: ignore[reportPrivateUsage]

    def run_session(self, video: CameraVideo | None = None) -> Session:
        session, cogmatrix = self.start()
        session.set_current_animal("animal-1")
        DataLogger(session, animal="animal-1", stage="s", name="result").save(
            {"trial": 1}
        )
        session.end()
        cogmatrix.finish(
            [
                session.animal_data_path("animal-1") / "s" / "result.jsonl",
                session.snapshot_path,
            ],
            video,
        )
        return session

    def record(self) -> UploadRecord:
        [directory] = list(self.state.iterdir())
        return RecordedRun.load(directory).record

    def upload(self) -> str:
        """Run ``mxbiflow upload`` for the one run left; gives what it printed."""
        [directory] = list(self.state.iterdir())
        with redirect_stdout(io.StringIO()) as output:
            upload_run(
                directory.name,
                records_dir=self.state,
                client_factory=self.fake,  # type: ignore[arg-type]
            )
        return output.getvalue()

    def listed(self) -> str:
        with redirect_stdout(io.StringIO()) as output:
            list_runs(self.state)
        return output.getvalue()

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
        self.run_session()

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
                "names": [
                    "animal-1/s/result.jsonl",
                    "session.json",
                    "subject-configs.json",
                ],
                "repository_id": UUID(REPOSITORY),
                "complete": False,
            },
        )
        self.assertEqual((recordings["names"], recordings["complete"]), ([], True))
        self.assertEqual(
            [Path(u["path"]).name for u in self.fake.uploads],
            ["result.jsonl", "session.json", "subject-configs.json"],
        )
        self.assertEqual(list(self.state.iterdir()), [])

    def test_registers_as_uploader_when_the_run_starts(self) -> None:
        self.start()

        self.assertEqual(self.names(), ["create", "upload_data"])
        self.assertEqual(self.data_calls()[0]["complete"], False)

    def test_an_offline_run_waits_for_the_command(self) -> None:
        self.fake.offline = True
        session = self.run_session()

        self.assertEqual(self.fake.tries, 1 + 4)  # the start does not wait
        record = self.record()
        self.assertIsNone(record.session_id)
        self.assertIsNotNone(record.ended_at)
        self.assertEqual(record.error, "offline")
        self.notify.assert_called_once()
        title, body = self.notify.call_args.args
        self.assertIn(TITLE, title)
        [directory] = list(self.state.iterdir())
        self.assertIn(f"mxbiflow upload {directory.name}", body)
        self.assertIn(str(session.absolute_data_path), body)
        self.assertIn(f"{directory.name}  {TITLE}: offline", self.listed())

        self.fake.offline = False
        self.assertIn("CogMatrix has run", self.upload())

        self.assertEqual(
            self.names(), ["create", "upload_data", "end", "upload_data", "upload_data"]
        )
        self.assertEqual(len(self.fake.uploads), 3)
        self.assertEqual(list(self.state.iterdir()), [])
        self.assertIn("has every run", self.listed())

    def test_the_next_run_does_not_touch_an_earlier_one(self) -> None:
        self.fake.refuse = {"upload"}
        self.run_session()
        [before] = list(self.state.iterdir())
        kept = (before / "run.json").read_bytes()
        self.fake.refuse = set()
        self.fake.calls.clear()

        self.start(number=1)

        self.assertEqual(self.names(), ["create", "upload_data"])
        self.assertEqual((before / "run.json").read_bytes(), kept)

    def test_a_dropped_request_is_tried_again(self) -> None:
        self.fake.fail = {"end", "upload"}
        self.run_session()

        self.assertEqual([s.state for s in self.steps.steps[:2]], ["done", "done"])
        self.assertEqual(len(self.fake.uploads), 3)
        self.notify.assert_not_called()
        self.assertEqual(list(self.state.iterdir()), [])

    def test_a_session_ended_without_an_answer_is_ended(self) -> None:
        self.fake.lose_answer = {"end"}

        self.run_session()

        self.assertEqual(self.names().count("end"), 1)
        self.assertEqual(list(self.state.iterdir()), [])

    def test_a_session_created_without_an_answer_is_not_created_again(self) -> None:
        self.fake.offline = True
        session, cogmatrix = self.start()
        self.fake.offline = False
        self.fake.lose_answer = {"create"}
        session.end()

        cogmatrix.finish([])

        self.assertEqual(self.names(), ["create"])

    def test_what_cogmatrix_refuses_is_not_tried_again(self) -> None:
        self.fake.refuse = {"end"}

        self.run_session()

        self.assertEqual(self.fake.tries, 3)  # create, register, end
        self.assertEqual(self.record().error, "end refused")

    def test_a_failed_notification_does_not_hide_the_failure(self) -> None:
        self.fake.refuse = {"end"}
        self.notify.side_effect = ConnectionError("no cogmoteGO")

        self.run_session()

        self.assertEqual(self.steps.steps[0].reason, "end refused")

    def test_an_unregistered_rig_tells_its_code(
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
            self.run_session()

        self.assertIn("No device has the code mxbi-01.", "\n".join(logs.output))
        self.assertIn("mxbi-01", self.notify.call_args.args[1])
        self.assertIsNone(self.record().session_id)

        self.upload()

        self.assertEqual(
            self.names(), ["create", "upload_data", "end", "upload_data", "upload_data"]
        )
        self.assertEqual(list(self.state.iterdir()), [])

    def test_the_command_does_not_repeat_done_steps(self) -> None:
        self.fake.refuse = {"upload"}
        self.run_session()

        self.assertEqual(self.names(), ["create", "upload_data", "end", "upload_data"])
        self.assertEqual(self.fake.uploads, [])
        [record_dir] = list(self.state.iterdir())
        self.fake.refuse = set()

        self.upload()

        self.assertEqual(
            self.names()[4:], ["upload_data", "upload_data"], "end is not repeated"
        )
        self.assertEqual(
            [u["name"] for u in self.fake.uploads],
            ["animal-1/s/result.jsonl", "session.json", "subject-configs.json"],
        )
        self.assertFalse(record_dir.exists())

    def test_a_mismatch_keeps_the_run_and_its_camera_video(self) -> None:
        camera_video = self.camera_video()
        self.fake.mismatch = {"session.json"}

        self.run_session(camera_video)

        [record_dir] = list(self.state.iterdir())
        self.assertTrue(camera_video.segments[0].is_file())
        _, _, results, _ = self.steps.steps
        self.assertEqual(results.state, "failed")
        self.assertIn("session.json", results.reason or "")

        self.fake.mismatch = set()  # someone invalidated the wrong asset
        self.upload()

        self.assertFalse(record_dir.exists())
        self.assertFalse(camera_video.segments[0].exists())

    def test_the_exports_are_uploaded_last_and_the_segments_deleted(self) -> None:
        camera_video = self.camera_video()
        self.fake.refuse = {"upload"}
        self.run_session(camera_video)

        self.assertTrue(camera_video.segments[0].is_file())
        self.fake.refuse = set()

        self.upload()

        self.assertEqual(
            [u["name"] for u in self.fake.uploads[3:]],
            [
                "camera-2026-10-27_09-00-00-000000.mp4",
                "camera-2026-10-27_09-00-00-000000.vtt",
            ],
        )
        self.assertFalse(camera_video.segments[0].exists())
        self.assertEqual(list(self.state.iterdir()), [])

    def test_a_failed_export_keeps_the_segments(
        self,
    ) -> None:
        camera_video = self.camera_video()
        self.export_error = ExportError("playback is off")

        self.run_session(camera_video)

        export, _, results, upload = self.steps.steps
        self.assertEqual(results.state, "done")
        self.assertEqual(
            (export.state, export.reason),
            ("failed", "playback is off"),
        )
        self.assertEqual(upload.state, "failed")
        self.assertTrue(camera_video.segments[0].is_file())
        self.assertEqual(len(self.fake.uploads), 3)  # nothing of the fMP4
        self.assertFalse(self.data_calls()[-1]["complete"])

        self.export_error = None
        self.upload()

        self.assertEqual(len(self.fake.uploads), 5)
        self.assertFalse(camera_video.segments[0].exists())
        self.assertEqual(list(self.state.iterdir()), [])

    def test_a_finished_export_is_not_repeated(self) -> None:
        camera_video = self.camera_video()
        self.fake.arrived |= {
            "session.json",
            "animal-1/s/result.jsonl",
            "subject-configs.json",
        }
        self.fake.refuse = {"upload"}
        self.run_session(camera_video)
        [record_dir] = list(self.state.iterdir())
        record = UploadRecord.model_validate_json((record_dir / "run.json").read_text())
        self.assertTrue(record.exported)
        assert record.camera_video is not None
        self.assertEqual(record.camera_video.segments, camera_video.segments)
        self.export_error = ExportError("MediaMTX is down now")
        self.fake.refuse = set()

        self.upload()

        self.assertEqual(self.exports, 1)
        self.assertEqual(list(self.state.iterdir()), [])

    def test_a_camera_video_removed_by_retention_is_skipped(self) -> None:
        camera_video = self.camera_video()
        camera_video.segments[0].unlink()

        self.run_session(camera_video)

        self.assertEqual(list(self.state.iterdir()), [])

    def test_a_completed_run_uploads_the_configurations_it_wrote_back(
        self,
    ) -> None:
        session = self.run_session()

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
        [subject] = session.subjects()
        self.assertEqual(
            json.loads(uploaded["content"]),
            {SUBJECT: subject.config.model_dump(mode="json")},
        )

    def test_an_aborted_run_ends_and_uploads_nothing(self) -> None:
        session, cogmatrix = self.start()
        DataLogger(session, animal="animal-1", stage="s", name="result").save({"t": 1})
        session.end()
        cogmatrix.abort(self.steps)

        # Its list stays open, so CogMatrix does not take the data as complete.
        self.assertEqual(self.names(), ["create", "upload_data", "end"])
        self.assertFalse(self.data_calls()[0]["complete"])
        self.assertEqual(self.fake.calls[2][1].status, ExperimentSessionStatus.aborted)
        self.assertEqual(self.steps.steps[0].state, "done")
        self.assertEqual(list(self.state.iterdir()), [])
        self.notify.assert_not_called()  # the crash report tells them

    def test_an_aborted_run_offline_ends_by_the_command(self) -> None:
        self.fake.offline = True
        session, cogmatrix = self.start()
        session.end()
        cogmatrix.abort(self.steps)
        self.fake.offline = False

        self.upload()

        self.assertEqual(self.names(), ["create", "upload_data", "end"])
        self.assertEqual(self.fake.calls[2][1].status, ExperimentSessionStatus.aborted)

    def test_finish_reports_each_step(self) -> None:
        self.run_session(self.camera_video())

        export, end, results, upload = self.steps.steps
        self.assertEqual(end.state, "done")
        self.assertEqual(
            end.url, f"https://matrix.example/sessions?session={UUID(int=7)}"
        )
        self.assertEqual((results.state, results.done, results.total), ("done", 3, 3))
        self.assertEqual(
            (export.state, export.done, export.total, export.in_bytes),
            ("done", 1000, 4, True),
        )
        self.assertEqual(
            (upload.state, upload.done, upload.total, upload.in_bytes),
            ("done", 1001, 1001, True),
        )

    def test_only_the_main_thread_tells_of_progress(self) -> None:
        threads: set[Thread] = set()
        self.steps.on_change(lambda: threads.add(current_thread()))

        self.run_session(self.camera_video())

        self.assertEqual(self.steps.steps[-1].done, 1001)
        self.assertEqual(threads, {main_thread()})

    def test_a_failed_upload_fails_the_steps_left(self) -> None:
        self.fake.refuse = {"upload"}

        self.run_session(self.camera_video())

        export, end, results, upload = self.steps.steps
        self.assertEqual((end.state, export.state), ("done", "done"))
        self.assertEqual((results.state, results.reason), ("failed", "upload refused"))
        self.assertEqual(upload.state, "failed")

    def interrupted(self) -> Session:
        """A run whose process died."""
        session, cogmatrix = self.start()
        self.die(cogmatrix)
        return session

    def test_the_command_aborts_a_run_that_never_ended(self) -> None:
        session = self.interrupted()
        session.set_current_animal("animal-1")
        logger = DataLogger(session, animal="animal-1", stage="s", name="result")
        logger.save({"trial": 1})

        self.assertIn("never ended", self.listed())
        printed = self.upload()

        self.assertEqual(self.names(), ["create", "upload_data", "end"])
        end = self.fake.calls[2][1]
        self.assertEqual(end.status, ExperimentSessionStatus.aborted)
        assert session.start_at is not None
        self.assertGreaterEqual(end.ended_at, session.start_at.replace(microsecond=0))
        self.assertEqual(self.fake.uploads, [])
        self.assertTrue(logger.path.is_file())
        self.assertEqual(list(self.state.iterdir()), [])
        self.assertIn(str(session.absolute_data_path), printed)

    def test_the_command_leaves_a_run_that_is_still_playing(self) -> None:
        self.start()

        self.assertIn("still running", self.listed())
        with self.assertRaisesRegex(SystemExit, "still running"):
            self.upload()

        self.assertEqual(self.names(), ["create", "upload_data"])

    def test_the_command_says_why_it_failed(self) -> None:
        self.fake.refuse = {"upload"}
        self.run_session()
        self.fake.refuse = {"end", "upload"}

        with self.assertRaisesRegex(SystemExit, "Not uploaded: upload refused"):
            self.upload()
        with self.assertRaisesRegex(SystemExit, "no run 20000101-1"):
            upload_run("20000101-1", records_dir=self.state)

    def test_a_run_that_died_at_once_ends_after_its_start(self) -> None:
        self.interrupted()

        self.upload()

        self.assertGreater(
            self.fake.calls[2][1].ended_at, self.fake.calls[0][1]["started_at"]
        )

    def test_a_record_in_another_format_is_kept_and_not_completed(self) -> None:
        self.fake.refuse = {"upload"}
        self.run_session()
        [record_dir] = list(self.state.iterdir())
        path = record_dir / "run.json"
        record = json.loads(path.read_text())
        record["run_files"] = record.pop("files")
        path.write_text(json.dumps(record))
        self.fake.refuse = set()
        calls = len(self.fake.calls)

        self.assertIn("unreadable record", self.listed())
        with self.assertRaisesRegex(SystemExit, "Cannot read the record"):
            self.upload()

        self.assertEqual(len(self.fake.calls), calls)
        self.assertTrue(path.is_file())


if __name__ == "__main__":
    unittest.main()
