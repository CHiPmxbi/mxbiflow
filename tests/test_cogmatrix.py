import io
import json
import logging
import os
import unittest
from collections.abc import Iterator
from contextlib import redirect_stdout
from datetime import UTC, datetime, timedelta
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Thread, current_thread, main_thread
from typing import Any
from unittest.mock import Mock, patch
from urllib.parse import parse_qs
from uuid import UUID, uuid4

import httpx
import stamina
from cogmatrix import CodeVersion
from cogmatrix.pending_session import PendingSession, SessionRecord
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey
from cryptography.hazmat.primitives.serialization import (
    Encoding,
    NoEncryption,
    PrivateFormat,
)
from test_session import make_session

from mxbiflow.cogsoma.camera.export import ExportError
from mxbiflow.cogsoma.camera.mediamtx import CameraVideo
from mxbiflow.cogsoma.cogmatrix.service import CogMatrix
from mxbiflow.cogsoma.cogmatrix.session_data import (
    SessionData,
    get_cogmatrix_state_path,
)
from mxbiflow.cogsoma.cogmatrix.upload_command import list_runs, upload_run
from mxbiflow.core.path import set_base_path
from mxbiflow.errors import RunRefused
from mxbiflow.infra.data_logger import (
    DataLogger,
)
from mxbiflow.infra.progress import Progress
from mxbiflow.models.session import Session
from mxbiflow.models.session_config import (
    CogMatrixConfig,
)
from mxbiflow.utils.logger import logger

SUBJECT = "66666666-6666-4666-8666-666666666666"
CONFIG = CogMatrixConfig(
    enabled=True,
    repository_id=UUID(int=6),
)
TITLE = "rig-3 session 1"
CODE = CodeVersion(
    repository="https://git.example/task.git", revision="0" * 40, dirty=False
)


class FakeCogMatrix:
    """App B's token, CogMatrix's REST API for devices and the storage, behind HTTPX.

    ``calls`` lists the create, file and end requests for a session. ``uploads`` lists every file that arrived.

    ``fail`` names the requests the network drops once, ``offline`` drops all to
    CogMatrix. ``refuse`` names the requests CogMatrix refuses. ``upload`` in either
    stands for sending a file. ``arrived`` names files CogMatrix has already, and
    ``mismatch`` those it has with other content.
    """

    def __init__(self) -> None:
        self.calls: list[tuple[str, dict[str, Any]]] = []
        self.session_ids: set[str] = set()
        self.fail: set[str] = set()
        self.refuse: set[str] = set()
        self.tries = 0
        self.reject_device = False
        self.offline = False
        self.arrived: set[str] = set()
        self.mismatch: set[str] = set()
        self.uploads: list[dict[str, Any]] = []
        self._names: dict[str, str] = {}
        self._stored: dict[str, bytes] = {}

    def handle(self, request: httpx.Request) -> httpx.Response:
        assert request.url.host in ("matrix.example", "s3.example")
        if request.url.path == "/api/auth/oauth2/token":
            assert request.url.host == "matrix.example"
            form = parse_qs(request.read().decode())
            assert form["client_id"] == ["synthetic-device"]
            assert form["grant_type"] == ["client_credentials"]
            assert form["client_assertion"]
            return httpx.Response(
                200,
                json={
                    "access_token": "app-b",
                    "token_type": "Bearer",
                    "expires_in": 3600,
                },
            )
        if request.url.host == "matrix.example":
            assert request.headers["authorization"] == "Bearer app-b"
        if request.url.host == "s3.example":
            self._drop("upload")
            self._stored[request.url.path[1:]] = request.read()
            return httpx.Response(200)
        self.tries += 1
        if self.offline:
            raise httpx.ConnectError("offline")
        prefix, kind, id, *rest = request.url.path.removeprefix("/api/").split("/")
        assert prefix == "device"
        if kind == "uploads":
            return self.complete(id)
        if self.reject_device:
            return httpx.Response(
                403, json={"code": "FORBIDDEN", "message": "Device disabled"}
            )
        self.session_ids.add(id)
        content = request.read()
        return self.session(
            rest[0] if rest else "create", json.loads(content) if content else {}
        )

    def session(self, name: str, body: dict[str, Any]) -> httpx.Response:
        if name in self.refuse:
            return refused(name)
        self._drop(name)
        self.calls.append((name, body))
        if name == "files":
            return self.files([file["name"] for file in body["files"]])
        return httpx.Response(200, json={})

    def files(self, names: list[str]) -> httpx.Response:
        uploads: list[dict[str, Any]] = []
        for name in names:
            if name in self.arrived or name in self.mismatch:
                continue
            id = str(uuid4())
            self._names[id] = name
            single = {"url": f"https://s3.example/{id}", "headers": {}}
            uploads.append({"id": id, "name": name, "single": single})
        mismatched = sorted(self.mismatch & set(names))
        return httpx.Response(200, json={"uploads": uploads, "mismatched": mismatched})

    def complete(self, id: str) -> httpx.Response:
        if "upload" in self.refuse:
            return refused("upload")
        name = self._names[id]
        self.arrived.add(name)
        self.uploads.append({"name": name, "content": self._stored[id]})
        return httpx.Response(200, json={})

    def _drop(self, name: str) -> None:
        if name in self.fail:
            self.fail.discard(name)
            raise httpx.ConnectError("down")


def refused(name: str) -> httpx.Response:
    return httpx.Response(
        400, json={"code": "BAD_USER_INPUT", "message": f"{name} refused"}
    )


class ResumeTimeTests(unittest.TestCase):
    def test_replay_uses_only_the_saved_end(self) -> None:
        from mxbiflow.cogsoma.cogmatrix.steps import END_SESSION, end_session

        pending = Mock(spec=PendingSession, url="https://matrix.example/session")
        ended = datetime(2026, 12, 17, 3, 4, 5, 6000, tzinfo=UTC)
        pending.record = Mock(ended_at=ended)
        progress = Progress()
        progress.add([END_SESSION])
        end_session(pending, progress)
        pending.end_session.assert_called_once_with(ended)

    def test_unfinished_run_is_retained_without_upload(self) -> None:
        pending = Mock(spec=PendingSession)
        pending.record = Mock(ended_at=None)
        with (
            TemporaryDirectory() as root,
            patch(
                "mxbiflow.cogsoma.cogmatrix.upload_command._directories",
                return_value=[Path(root)],
            ),
            patch(
                "mxbiflow.cogsoma.cogmatrix.upload_command._load_locked",
                return_value=(pending, Mock()),
            ),
            self.assertRaisesRegex(SystemExit, "no saved end time"),
        ):
            upload_run(Path(root).name)
        pending.release.assert_called_once()
        pending.create_session.assert_not_called()
        pending.end_session.assert_not_called()
        pending.forget.assert_not_called()


class CogMatrixTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary_directory = TemporaryDirectory()
        self.root = Path(self._temporary_directory.name)
        set_base_path(self.root)
        self.state = get_cogmatrix_state_path()
        key = self.root / "synthetic.pem"
        key.write_bytes(
            Ed25519PrivateKey.generate().private_bytes(
                Encoding.PEM, PrivateFormat.PKCS8, NoEncryption()
            )
        )
        key.chmod(0o600)
        self.enterContext(
            patch.dict(
                os.environ,
                {
                    "COGMATRIX_ENDPOINT": "https://matrix.example/api/graphql",
                    "COGMATRIX_DEVICE_CLIENT_ID": "synthetic-device",
                    "COGMATRIX_DEVICE_KEY_ID": "test-key",
                    "COGMATRIX_DEVICE_KEY_FILE": str(key),
                },
            )
        )
        self.fake = FakeCogMatrix()
        self.steps = Progress()
        (self.root / ".git").mkdir()
        self.patch("code_version", return_value=CODE)
        requests = patch(
            "httpx.HTTPTransport.handle_request", side_effect=self.fake.handle
        )
        requests.start()
        self.addCleanup(requests.stop)
        self.notify = self.patch("notify")
        waits = stamina.set_testing(True, attempts=10, cap=True)
        waits.__enter__()
        self.addCleanup(waits.__exit__, None, None, None)
        self.exports = 0
        self.export_error: Exception | None = None
        export = patch(
            "mxbiflow.cogsoma.camera.service.export_video",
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
        session = make_session(
            id=UUID(SUBJECT), number=number, data_root=self.root / "data"
        )
        session.start()
        cogmatrix = CogMatrix(session, CONFIG, self.steps, title=TITLE)
        self.addCleanup(self.die, cogmatrix)
        return session, cogmatrix

    def die(self, cogmatrix: CogMatrix) -> None:
        """The process ends: the system releases the lock of its run."""
        cogmatrix._cogmatrix_session.release()  # pyright: ignore[reportPrivateUsage]

    def run_session(
        self, video: CameraVideo | None = None, *, offline_after_start: bool = False
    ) -> Session:
        session, cogmatrix = self.start()
        self.fake.offline = offline_after_start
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

    def record(self) -> SessionRecord:
        [directory] = list(self.state.iterdir())
        record = PendingSession.load(directory).record
        assert isinstance(record, SessionRecord)
        return record

    def upload(self) -> str:
        """Run the upload command for the one run left; gives what it printed."""
        [directory] = list(self.state.iterdir())
        with redirect_stdout(io.StringIO()) as output:
            upload_run(directory.name)
        return output.getvalue()

    def listed(self) -> str:
        with redirect_stdout(io.StringIO()) as output:
            list_runs()
        return output.getvalue()

    def camera_video(self) -> CameraVideo:
        segment = self.root / "2026-10-27_09-00-00-000000.mp4"
        segment.write_bytes(b"fmp4")
        return CameraVideo(
            segments=[segment],
            stopped=datetime.now(UTC),
            captions=[],
            capture_latency=timedelta(),
        )

    def export(
        self,
        _video: CameraVideo,
        directory: Path,
    ) -> Iterator[int]:
        self.exports += 1
        if self.export_error is not None:
            raise self.export_error
        directory.mkdir(parents=True, exist_ok=True)
        (directory / "2026-10-27_09-00-00-000000.mp4").write_bytes(b"x" * 1000)
        (directory / "2026-10-27_09-00-00-000000.vtt").write_bytes(b"x")
        yield 1000

    def names(self) -> list[str]:
        return [name for name, _ in self.fake.calls]

    def declared(self) -> list[list[str]]:
        """The names of each request for files."""
        return [
            [file["name"] for file in body["files"]]
            for name, body in self.fake.calls
            if name == "files"
        ]

    def test_end_without_any_upload_requires_no_finish(self) -> None:
        session, matrix = self.start()
        with matrix:
            session.end()
            matrix.end()
        self.assertEqual(self.names(), ["create", "end"])
        self.assertTrue(self.record().ended)
        self.assertFalse(self.record().files)

    def test_zero_files_then_append_after_restart(self) -> None:
        session, matrix = self.start()
        session.end()
        matrix.finish()
        self.assertEqual(self.names(), ["create", "end"])
        record = self.record()
        self.assertTrue(record.ended)
        late = session.data_path / "late.txt"
        (session.data_root / late).write_bytes(b"later")
        [directory] = self.state.iterdir()
        with redirect_stdout(io.StringIO()):
            from mxbiflow.cogsoma.__main__ import main

            with patch("mxbiflow.cogsoma.__main__.set_base_path"):
                main(["upload", directory.name, str(late)])
        self.assertEqual(self.names(), ["create", "end", "files"])
        self.assertEqual(self.fake.uploads, [{"name": "late.txt", "content": b"later"}])
        self.assertEqual(self.fake.session_ids, {str(record.session_id)})
        self.assertFalse(self.record().files)

    def test_live_files_are_independent_of_end(self) -> None:
        session, matrix = self.start()
        early = session.data_path / "early.txt"
        (session.data_root / early).write_bytes(b"early")
        self.fake.refuse = {"upload"}
        self.assertFalse(matrix.upload([early]))
        self.assertIsNone(self.record().ended_at)
        self.fake.refuse.clear()
        self.assertTrue(matrix.upload([early]))
        self.assertNotIn("end", self.names())
        session.end()
        matrix.finish()
        self.assertTrue(self.record().ended)
        self.assertFalse(self.record().files)
        self.assertEqual(len(self.fake.uploads), 1)
        self.assertEqual(self.names()[-1], "end")

    def test_records_a_run_and_keeps_its_identity(self) -> None:
        session = self.run_session()

        self.assertEqual(self.names(), ["create", "end", "files"])
        create = self.fake.calls[0][1]
        self.assertEqual(create["experiment"], "TestTask")
        self.assertEqual(create["repositoryId"], str(UUID(int=6)))
        self.assertNotIn("endedAt", create)
        assert session.start_at is not None and session.end_at is not None
        for moment, stamp in (
            (session.start_at, create["startedAt"]),
            (session.end_at, self.fake.calls[1][1]["endedAt"]),
        ):
            self.assertEqual(
                datetime.fromisoformat(stamp),
                moment.replace(microsecond=moment.microsecond // 1000 * 1000),
            )
        self.assertNotIn("protocolId", create)
        self.assertNotIn("experimentGrantId", create)
        self.assertEqual(create["subjectIds"], [SUBJECT])
        self.assertNotIn("projectId", create)
        self.assertNotIn("operator", create)
        self.assertEqual(create["code"]["revision"], CODE.revision)
        self.assertEqual(create["title"], TITLE)
        self.assertEqual(self.fake.calls[1][1]["status"], "completed")
        self.assertNotIn("repositoryId", self.fake.calls[2][1])
        files = ["animal-1/s/result.jsonl", "session.json", "subject-configs.json"]
        self.assertEqual(self.declared(), [files])
        self.assertEqual([u["name"] for u in self.fake.uploads], files)
        self.assertEqual(len(self.fake.session_ids), 1)
        self.assertTrue(list(self.state.iterdir()))

    def test_distinct_sessions_can_record_to_two_repositories(self) -> None:
        for number in (6, 7):
            session = make_session(
                id=UUID(SUBJECT), number=number, data_root=self.root / "data"
            )
            session.start()
            recording = CogMatrix(
                session,
                CONFIG.model_copy(update={"repository_id": UUID(int=number)}),
                Progress(),
                title=TITLE,
            )
            self.addCleanup(self.die, recording)
        creates = [body for method, body in self.fake.calls if method == "create"]
        self.assertEqual(
            [body["repositoryId"] for body in creates],
            [str(UUID(int=i)) for i in (6, 7)],
        )

    def test_parent_checkout_is_never_used(self) -> None:
        (self.root / ".git").rmdir()
        with patch("mxbiflow.cogsoma.cogmatrix.service.code_version") as version:
            self.run_session()
        version.assert_not_called()
        self.assertNotIn("code", self.fake.calls[0][1])

    def test_private_remote_details_never_enter_pending_state(self) -> None:
        source = CodeVersion(
            repository="https://demo:secret@example.invalid/team/task.git?token=private#fragment",
            revision=CODE.revision,
            dirty=True,
        )
        with patch(
            "mxbiflow.cogsoma.cogmatrix.service.code_version", return_value=source
        ):
            self.run_session(offline_after_start=True)
        code = self.fake.calls[0][1]["code"]
        self.assertEqual(
            code,
            {
                "repository": "https://example.invalid/team/task.git",
                "revision": CODE.revision,
                "dirty": True,
            },
        )
        saved = self.record().code
        assert saved is not None
        self.assertEqual(saved.repository, code["repository"])

    def test_missing_git_metadata_still_records_and_resumes(self) -> None:
        with patch(
            "mxbiflow.cogsoma.cogmatrix.service.code_version", return_value=None
        ) as version:
            self.run_session(offline_after_start=True)
            self.assertIsNone(self.record().code)
            self.fake.offline = False
            self.upload()
        version.assert_called_once_with(self.root)
        self.assertNotIn("code", self.fake.calls[0][1])
        self.assertEqual(self.names().count("create"), 1)
        self.assertNotIn("close", self.names())

    def test_no_git_omits_code(self) -> None:
        with patch(
            "mxbiflow.cogsoma.cogmatrix.service.code_version",
            side_effect=RuntimeError("no git"),
        ) as version:
            self.run_session()
        version.assert_called_once_with(self.root)
        self.assertNotIn("code", self.fake.calls[0][1])

    def test_no_empty_uploader_registration(self) -> None:
        self.start()

        self.assertEqual(self.names(), ["create"])

    def test_the_requests_are_logged_as_far_as_mxbiflow_logs(self) -> None:
        requests = logging.getLogger("cogmatrix")
        self.addCleanup(requests.setLevel, requests.level)
        self.addCleanup(logger.setLevel, logger.level)
        logger.setLevel(logging.DEBUG)

        self.start()

        self.assertTrue(requests.isEnabledFor(logging.INFO))

    def test_registration_offline_refuses_and_only_reconciles_abort(self) -> None:
        self.fake.offline = True
        with self.assertRaisesRegex(RunRefused, "registration unconfirmed"):
            self.start()
        original = self.record()
        self.assertEqual(original.status.value, "aborted")
        self.fake.offline = False
        self.upload()
        self.assertEqual(self.fake.session_ids, {str(original.session_id)})
        self.assertEqual(self.names(), ["create", "end"])
        self.assertEqual(self.fake.calls[-1][1]["status"], "aborted")
        self.assertFalse(self.fake.uploads)

    def test_lost_registration_response_aborts_same_id(self) -> None:
        self.fake.fail = {"create"}
        with self.assertRaisesRegex(RunRefused, "registration unconfirmed"):
            self.start()
        self.assertEqual(len(self.fake.session_ids), 1)
        self.assertEqual(self.fake.calls[-1][1]["status"], "aborted")
        self.assertFalse(self.fake.uploads)

    def test_an_offline_run_waits_for_the_command(self) -> None:
        session = self.run_session(offline_after_start=True)

        record = self.record()
        self.assertTrue(record.created)
        self.assertEqual(record.ended_at, session.end_at)
        self.assertEqual(record.started_at, session.start_at)
        self.assertIn("offline", record.error or "")
        self.notify.assert_called_once()
        title, body = self.notify.call_args.args
        self.assertIn(TITLE, title)
        [directory] = list(self.state.iterdir())
        self.assertIn(f"mxbiflow.cogsoma upload {directory.name}", body)
        self.assertIn(str(session.absolute_data_path), body)
        self.assertIn(f"{directory.name}  {TITLE}: {record.error}", self.listed())

        self.fake.offline = False
        self.assertIn("No pending transfers", self.upload())

        self.assertEqual(self.names(), ["create", "end", "files"])
        self.assertEqual(len(self.fake.uploads), 3)
        self.assertTrue(list(self.state.iterdir()))
        self.assertIn("no pending transfers", self.listed())

    def test_initial_403_refuses_once_without_pending_upload(self) -> None:
        self.fake.reject_device = True
        with self.assertRaisesRegex(RunRefused, "Device disabled"):
            self.start()
        self.assertEqual(self.fake.tries, 1)
        self.assertFalse(self.fake.calls)
        self.assertFalse(self.fake.uploads)
        self.assertEqual(list(self.state.iterdir()), [])
        self.notify.assert_not_called()

    def test_end_is_sent_before_preparation_and_export(self) -> None:
        def prepare() -> Path:
            self.assertEqual(self.names(), ["create", "end"])
            raise OSError("no space")

        with patch.object(
            CogMatrix, "_write_subject_configs", side_effect=prepare
        ) as save:
            self.run_session(self.camera_video())
        save.assert_called_once()
        self.assertEqual(self.steps.steps[1].reason, "no space")
        self.assertTrue(self.record().ended)
        self.assertEqual(self.exports, 1)
        self.assertEqual(self.fake.calls[1][1]["status"], "completed")

    def test_offline_end_attempt_precedes_video_export_and_retries(self) -> None:
        self.fake.offline = False
        attempts = []
        original = self.fake.session

        def fail_end(name: str, body: dict[str, Any]) -> httpx.Response:
            if name == "end":
                attempts.append("end")
                raise httpx.ConnectError("offline")
            return original(name, body)

        def export(video: CameraVideo, directory: Path) -> Iterator[int]:
            attempts.append("export")
            yield from self.export(video, directory)

        with (
            patch.object(self.fake, "session", side_effect=fail_end),
            patch("mxbiflow.cogsoma.camera.service.export_video", side_effect=export),
        ):
            self.run_session(self.camera_video())
        self.assertEqual(attempts[0], "end")
        self.assertEqual(attempts[-1], "export")
        self.assertEqual(len(self.fake.uploads), 5)
        self.assertFalse(self.record().ended)
        self.upload()
        self.assertTrue(self.record().ended)
        self.assertEqual(len(self.fake.uploads), 5)

    def test_end_refusal_does_not_block_independent_files(self) -> None:
        self.fake.refuse = {"end"}
        self.run_session()
        self.assertEqual(len(self.fake.uploads), 3)
        self.assertFalse(self.record().ended)
        self.assertFalse(self.record().files)
        self.fake.refuse.clear()
        self.upload()
        self.assertEqual(self.names()[-1], "end")
        self.assertEqual(len(self.fake.uploads), 3)

    def test_disabled_device_after_start_keeps_pending_data(self) -> None:
        self.run_session(offline_after_start=True)
        record = self.record()
        self.fake.offline = False
        self.fake.reject_device = True
        with self.assertRaises(SystemExit):
            self.upload()
        self.assertEqual(self.record().session_id, record.session_id)
        self.assertEqual(self.record().device_client_id, "synthetic-device")
        self.assertEqual(self.record().repository_id, UUID(int=6))
        self.assertFalse(self.fake.uploads)
        self.assertTrue(all(path.exists() for path in record.files.values()))

    def test_retry_is_bound_to_the_original_device_app_and_repository(self) -> None:
        self.run_session(offline_after_start=True)
        original = self.record()
        self.assertEqual(original.device_client_id, "synthetic-device")
        self.assertEqual(original.repository_id, UUID(int=6))
        self.fake.offline = False
        for changed in (
            {"COGMATRIX_DEVICE_CLIENT_ID": "another-device"},
            {"COGMATRIX_ENDPOINT": "https://another.example/api/graphql"},
        ):
            with (
                self.subTest(changed),
                patch.dict(os.environ, changed),
                self.assertRaises(SystemExit),
            ):
                self.upload()
            self.assertEqual(self.names(), ["create"])
            self.assertEqual(self.record().session_id, original.session_id)
        self.upload()
        self.assertEqual(self.fake.calls[0][1]["repositoryId"], str(UUID(int=6)))
        self.assertEqual(self.fake.session_ids, {str(original.session_id)})

    def test_the_next_run_does_not_touch_an_earlier_one(self) -> None:
        self.fake.refuse = {"upload"}
        self.run_session()
        [before] = list(self.state.iterdir())
        kept = (before / "record.json").read_bytes()
        self.fake.refuse = set()
        self.fake.calls.clear()

        self.start(number=1)

        self.assertEqual(self.names(), ["create"])
        self.assertEqual((before / "record.json").read_bytes(), kept)

    def test_a_dropped_request_is_tried_again(self) -> None:
        self.fake.fail = {"end", "upload"}
        self.run_session()

        self.assertEqual([s.state for s in self.steps.steps[-2:]], ["done", "done"])
        self.assertEqual(len(self.fake.uploads), 3)
        self.notify.assert_not_called()
        self.assertTrue(list(self.state.iterdir()))

    def test_a_failed_notification_does_not_hide_the_failure(self) -> None:
        self.fake.refuse = {"end"}
        self.notify.side_effect = ConnectionError("no cogmoteGO")

        self.run_session()

        self.assertEqual(self.steps.steps[0].reason, "end refused")

    def test_an_unregistered_rig_tells_its_code(
        self,
    ) -> None:
        answer = httpx.Response(
            403,
            json={
                "code": "FORBIDDEN",
                "reason": "UNREGISTERED_DEVICE",
                "message": "No device has the code mxbi-01.",
            },
        )

        with (
            patch.object(self.fake, "session", return_value=answer),
            self.assertRaisesRegex(RunRefused, "No device has the code mxbi-01"),
        ):
            self.start()
        self.assertEqual(self.fake.tries, 1)
        self.notify.assert_not_called()
        self.assertEqual(list(self.state.iterdir()), [])

    def test_the_command_does_not_repeat_done_steps(self) -> None:
        self.fake.refuse = {"upload"}
        self.run_session()

        self.assertEqual(self.names(), ["create", "end", "files"])
        self.assertEqual(self.fake.uploads, [])
        [record_dir] = list(self.state.iterdir())
        self.fake.refuse = set()

        self.upload()

        self.assertEqual(self.names()[3:], ["files"], "end is not repeated")
        self.assertEqual(
            [u["name"] for u in self.fake.uploads],
            ["animal-1/s/result.jsonl", "session.json", "subject-configs.json"],
        )
        self.assertTrue(record_dir.exists())

    def test_a_mismatch_keeps_only_the_failed_result(self) -> None:
        camera_video = self.camera_video()
        self.fake.mismatch = {"session.json"}

        self.run_session(camera_video)

        [record_dir] = list(self.state.iterdir())
        self.assertFalse(camera_video.segments[0].exists())
        self.assertEqual(len(self.fake.uploads), 4)
        self.assertEqual(list(self.record().files), ["session.json"])
        _, _, results, _ = self.steps.steps[-4:]
        self.assertEqual(results.state, "failed")
        self.assertIn("session.json", results.reason or "")

        self.fake.mismatch = set()  # someone invalidated the wrong asset
        self.upload()

        self.assertTrue(record_dir.exists())
        self.assertFalse(camera_video.segments[0].exists())

    def test_only_failed_video_asset_is_retried(self) -> None:
        video = self.camera_video()
        name = "camera-2026-10-27_09-00-00-000000.vtt"
        self.fake.mismatch = {name}
        self.run_session(video)
        self.assertEqual(list(self.record().files), [name])
        self.assertTrue(self.record().ended)
        self.assertTrue(video.segments[0].exists())
        self.fake.mismatch.clear()
        self.fake.calls.clear()
        self.upload()
        self.assertEqual(self.declared(), [[name]])
        self.assertFalse(self.record().files)
        self.assertFalse(video.segments[0].exists())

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
        self.assertTrue(list(self.state.iterdir()))

    def test_a_failed_export_keeps_the_segments(
        self,
    ) -> None:
        camera_video = self.camera_video()
        self.export_error = ExportError("playback is off")

        self.run_session(camera_video)

        _, _, export, results, upload = self.steps.steps
        self.assertEqual(results.state, "done")
        self.assertEqual(
            (export.state, export.reason),
            ("failed", "playback is off"),
        )
        self.assertEqual(upload.state, "failed")
        self.assertTrue(camera_video.segments[0].is_file())
        self.assertEqual(len(self.fake.uploads), 3)  # nothing of the fMP4
        self.assertNotIn("close", self.names())

        self.export_error = None
        self.upload()

        self.assertEqual(len(self.fake.uploads), 5)
        self.assertFalse(camera_video.segments[0].exists())
        self.assertTrue(list(self.state.iterdir()))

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
        session_data = SessionData.load(record_dir)
        self.assertTrue(session_data.exported)
        assert session_data.camera_video is not None
        self.assertEqual(session_data.camera_video.segments, camera_video.segments)
        self.export_error = ExportError("MediaMTX is down now")
        self.fake.refuse = set()

        self.upload()

        self.assertEqual(self.exports, 1)
        self.assertTrue(list(self.state.iterdir()))

    def test_a_camera_video_removed_by_retention_is_skipped(self) -> None:
        camera_video = self.camera_video()
        camera_video.segments[0].unlink()

        self.run_session(camera_video)

        self.assertTrue(list(self.state.iterdir()))

    def test_a_completed_run_uploads_the_configurations_it_wrote_back(
        self,
    ) -> None:
        session = self.run_session()

        [uploaded] = [
            u for u in self.fake.uploads if u["name"] == "subject-configs.json"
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
        with self.assertRaises(RuntimeError), cogmatrix:
            raise RuntimeError("crash")

        self.assertEqual(self.names(), ["create", "end"])
        self.assertEqual(self.fake.calls[1][1]["status"], "aborted")
        self.assertEqual(self.steps.steps[0].state, "done")
        self.assertTrue(list(self.state.iterdir()))
        self.notify.assert_not_called()  # the crash report tells them

    def test_an_aborted_run_offline_ends_by_the_command(self) -> None:
        session, cogmatrix = self.start()
        self.fake.offline = True
        session.end()
        with self.assertRaises(RuntimeError), cogmatrix:
            raise RuntimeError("crash")
        self.fake.offline = False

        self.upload()

        self.assertEqual(self.names(), ["create", "end"])
        self.assertEqual(self.fake.calls[1][1]["status"], "aborted")

    def test_finish_reports_each_step(self) -> None:
        self.run_session(self.camera_video())

        end, _, export, results, upload = self.steps.steps
        self.assertEqual(end.state, "done")
        self.assertEqual(
            end.url,
            f"https://matrix.example/sessions?session={self.fake.session_ids.pop()}",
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

    def test_multiple_file_failures_do_not_change_the_session_end(self) -> None:
        self.fake.refuse = {"upload"}

        self.run_session(self.camera_video())

        end, _, export, results, upload = self.steps.steps
        self.assertEqual((end.state, export.state), ("done", "done"))
        self.assertEqual(results.state, "failed")
        self.assertIn("failed", (results.reason or "").lower())
        self.assertEqual(upload.state, "failed")

    def interrupted(self) -> Session:
        """A run whose process died."""
        session, cogmatrix = self.start()
        self.die(cogmatrix)
        return session

    def test_confirmed_session_can_append_without_inventing_an_end(self) -> None:
        session = self.interrupted()
        late = session.data_path / "late.txt"
        (session.data_root / late).write_text("recovered")
        [directory] = self.state.iterdir()
        with redirect_stdout(io.StringIO()):
            upload_run(directory.name, (late,))
        self.assertEqual(self.names(), ["create", "files"])
        self.assertIsNone(self.record().ended_at)
        self.assertFalse(self.record().ended)

    def test_missing_end_time_never_uses_file_timestamps(self) -> None:
        session = self.interrupted()
        session.set_current_animal("animal-1")
        logger = DataLogger(session, animal="animal-1", stage="s", name="result")
        logger.save({"trial": 1})
        self.assertIn("no saved end time", self.listed())
        with self.assertRaisesRegex(SystemExit, "no saved end time"):
            self.upload()
        self.assertEqual(self.names(), ["create"])
        self.assertEqual(self.fake.uploads, [])
        self.assertTrue(logger.path.is_file())
        self.assertIn("no saved end time", self.listed())

    def test_the_command_leaves_a_run_that_is_still_playing(self) -> None:
        self.start()

        self.assertIn("still running", self.listed())
        with self.assertRaisesRegex(SystemExit, "still running"):
            self.upload()

        self.assertEqual(self.names(), ["create"])

    def test_the_command_says_why_it_failed(self) -> None:
        self.fake.refuse = {"upload"}
        self.run_session()
        self.fake.refuse = {"end", "upload"}

        with self.assertRaisesRegex(SystemExit, "Not uploaded: .*failed"):
            self.upload()
        with self.assertRaisesRegex(SystemExit, "no run 20000101-1"):
            upload_run("20000101-1")

    def test_legacy_resume_never_recreates_or_rewrites_uncertain_session(self) -> None:
        self.run_session(offline_after_start=True)
        [directory] = self.state.iterdir()
        path = directory / "record.json"
        data = json.loads(path.read_bytes())
        self.assertEqual(data["format_version"], 4)
        data.pop("experiment")
        data.update(
            format_version=2,
            protocol_id=str(UUID(int=9)),
            project_id=None,
            created=False,
            registered=False,
        )
        original = json.dumps(data).encode()
        path.write_bytes(original)
        self.fake.offline = False
        calls = list(self.fake.calls)
        with self.assertRaisesRegex(SystemExit, "legacy|[Uu]nconfirmed"):
            self.upload()
        self.assertEqual(path.read_bytes(), original)
        self.assertEqual(self.fake.calls, calls)
        data.update(created=True, registered=True)
        path.write_text(json.dumps(data))
        self.upload()
        self.assertEqual(self.names().count("create"), 1)
        self.assertEqual(self.fake.session_ids, {data["session_id"]})
        self.assertNotIn("close", self.names())

    def test_a_record_in_another_format_is_kept_and_not_completed(self) -> None:
        self.fake.refuse = {"upload"}
        self.run_session()
        [record_dir] = list(self.state.iterdir())
        path = record_dir / "record.json"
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
