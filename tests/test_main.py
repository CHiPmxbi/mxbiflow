"""Whole runs through an experiment's ``main``, with cogmote, CogMatrix and the rig mocked."""

import json
import os
import unittest
from collections.abc import Callable
from contextlib import ExitStack, redirect_stderr, redirect_stdout
from datetime import UTC, datetime, timedelta
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import ANY, MagicMock, Mock, patch
from uuid import UUID

from cogmatrix import CodeVersion, ExperimentSessionStatus
from cogmatrix.pending_session import SessionRecord
from subjects import make_subject

from mxbiflow import __main__ as local_cli
from mxbiflow.cogsoma import (
    Camera,
    CogMatrix,
    Cogmote,
    failures,
    launch,
    load_config,
    parse_flags,
    report_failures,
    start,
)
from mxbiflow.cogsoma import (
    __main__ as cli,
)
from mxbiflow.cogsoma.camera import service as camera_service
from mxbiflow.cogsoma.camera.captions import Caption
from mxbiflow.cogsoma.camera.mediamtx import CameraStartError, CameraVideo
from mxbiflow.cogsoma.cogmatrix import service as cogmatrix_service
from mxbiflow.cogsoma.cogmatrix.session_data import SessionData
from mxbiflow.cogsoma.cogmote import service as cogmote_service
from mxbiflow.cogsoma.cogmote.device_status import CogmoteStatusError
from mxbiflow.cogsoma.rig import SavedLocally, SavedToCogmote
from mxbiflow.core.configuration import Configuration
from mxbiflow.core.hardware import save_hardware
from mxbiflow.core.path import (
    get_database_path,
    get_run_config_path,
    set_base_path,
)
from mxbiflow.driver import MXBIModel
from mxbiflow.driver.mxbi.factory import CameraConfig
from mxbiflow.errors import DeviceFailed, RunRefused
from mxbiflow.infra.progress import Progress, StepProgress
from mxbiflow.models.session_config import CogMatrixConfig, SessionConfig
from mxbiflow.models.trial import TrialMark
from mxbiflow.scene import SceneManager
from mxbiflow.ui.run_end_window import FinishWindow, window
from mxbiflow.validation import UnfitConfigError

REPOSITORY = UUID(int=2)
MIRA = UUID(int=3)
SUBJECT = make_subject("Mira", "t1", id=MIRA)

HARDWARE = MXBIModel()
SESSION = SessionConfig(send_report=True, subjects=(SUBJECT,), unknown_animal_as="Mira")
MATRIX = CogMatrixConfig(enabled=True, repository_id=REPOSITORY)
LOCAL = Configuration(session=SESSION, hardware=HARDWARE)
FROM_COGMOTE = SESSION
START = datetime(2026, 12, 16, 9, tzinfo=UTC)
CODE = CodeVersion(
    repository="https://git.example/task.git", revision="0" * 40, dirty=False
)
SNAPSHOT = Path("20261216/7/session.json")
VIDEO = CameraVideo(
    segments=[],
    stopped=datetime.now(UTC),
    captions=[],
    capture_latency=timedelta(milliseconds=40),
)


RECORDED = SESSION.model_copy(update={"record_video": True})


class MainTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.data = Path(directory.name)
        home = patch.dict(
            os.environ,
            {
                "HOME": directory.name,
                "COGMATRIX_ENDPOINT": "https://matrix.example/api/graphql",
                "COGMATRIX_DEVICE_CLIENT_ID": "synthetic-device",
            },
        )
        home.start()
        self.addCleanup(home.stop)
        set_base_path(self.data)
        (self.data / ".git").mkdir()
        save_hardware(HARDWARE, None)
        (self.data / SNAPSHOT).parent.mkdir(parents=True)
        (self.data / SNAPSHOT).write_text("{}")
        self.session = Mock(
            config=SESSION,
            start_at=START,
            end_at=START + timedelta(seconds=5),
            note="",
            experiment="task",
            session_id=7,
            data_root=self.data,
            data_path=SNAPSHOT.parent,
            absolute_data_path=self.data / SNAPSHOT.parent,
        )
        self.session.subjects.return_value = (SUBJECT,)
        self.scenes = SceneManager()
        self.game = MagicMock(session=self.session)
        self.game.mxbiflow.session = self.session
        self.game.mxbiflow.trials = []
        self.mocks = {
            name: Mock(**kwargs)
            for name, kwargs in {
                "run_rig_wizard": {"return_value": SavedLocally()},
                "send_session_report": {"return_value": "https://mote/r/1"},
                "build_session_report": {},
                "CogmoteStatus": {},
                "TrialPublisher": {},
                "RemoteControl": {},
                "summarize": {},
                "StatusReporter": {},
                "open_run_end_window": {},
                "send_crash_report": {},
                "notify": {},
                "PendingSession": {},
                "complete": {},
                "queue_files": {},
                "complete_aborted": {},
                "export_camera_video": {},
                "code_version": {"return_value": CODE},
                "clear_trials": {},
                "CameraRecording": {},
                "export_with_progress": {},
            }.items()
        }
        self.mocks["notify_ready"] = self.enterContext(
            patch.object(failures.Startup, "ready")
        )
        self.mocks["notify_failed"] = self.enterContext(
            patch.object(failures.Startup, "reject")
        )

        for module in (
            camera_service,
            cogmatrix_service,
            cogmote_service,
            failures,
            window,
            start,
        ):
            for name, mock in self.mocks.items():
                if hasattr(module, name):
                    patcher = patch.object(module, name, mock)
                    patcher.start()
                    self.addCleanup(patcher.stop)
        self.cogmatrix_session = self.mocks["PendingSession"].return_value
        self.cogmatrix_session.directory = self.data / "pending"
        self.camera = self.mocks["CameraRecording"].return_value
        self.status = self.mocks["CogmoteStatus"].return_value
        self.reporter = self.mocks["StatusReporter"].return_value
        self.window = self.mocks["open_run_end_window"].return_value
        self.trial_publisher = self.mocks["TrialPublisher"].return_value
        self.remote_control = self.mocks["RemoteControl"].return_value
        self.init_gameloop = Mock(return_value=self.game)
        self.show_summary = Mock()
        self.config_file = self.data / "c.json"
        self.write_config(FROM_COGMOTE)

    def write_config(self, config: Configuration | SessionConfig) -> None:
        self.local = isinstance(config, Configuration)
        self.config_file.write_text(
            config.session.model_dump_json()
            if isinstance(config, Configuration)
            else config.model_dump_json()
        )

    def run_main(
        self,
        *,
        by_hand: bool = False,
        records: bool = True,
        shows_progress: bool = True,
        finishes: bool = True,
        finishes_cogmatrix: bool = True,
        after: Callable[[], None] = lambda: None,
    ) -> None:
        """Exercise individual service lifecycles. LauncherTests uses the actual entry."""

        @report_failures
        def main() -> None:
            with ExitStack() as stack:
                startup = (
                    stack.enter_context(failures.ManagedStartup())
                    if not self.local and not by_hand
                    else None
                )
                config = load_config(self.scenes, None if by_hand else self.config_file)
                if config is None:
                    return
                if startup is None:
                    run_local(config)
                else:
                    run_remote(config.session, startup)

        def run_local(config: Configuration) -> None:
            game = self.init_gameloop(self.scenes, config.session, config.hardware)
            with game:
                game.play()
            self.show_summary(game)

        def run_remote(config: SessionConfig, startup: failures.ManagedStartup) -> None:

            game = self.init_gameloop(self.scenes, config, HARDWARE)
            progress = Progress()
            with ExitStack() as services:
                services.enter_context(game)
                cogmote = services.enter_context(Cogmote(game, progress))
                cogmatrix = None
                if records:
                    cogmatrix = services.enter_context(
                        CogMatrix(
                            game.session,
                            config.cogmatrix if config.cogmatrix.enabled else MATRIX,
                            progress,
                            title="rig-3 session 7",
                        )
                    )
                camera = services.enter_context(
                    Camera(
                        game,
                        CameraConfig(capture_latency_ms=40)
                        if config.record_video
                        else None,
                        progress,
                    )
                )

                cogmote.started()
                startup.ready()
                game.play(
                    trial_publisher=cogmote.trial_publisher,
                    remote_control=cogmote.remote_control,
                )

                cogmote.finishing()
                with ExitStack() as window:
                    if shows_progress:
                        window.enter_context(FinishWindow(game, progress))
                    video = camera.stop()
                    if not finishes:
                        return
                    cogmote.finish()
                    if cogmatrix is None:
                        camera.export(video)
                    elif finishes_cogmatrix:
                        cogmatrix.finish([SNAPSHOT], video)
                    after()

        argv = (
            ["main.py"]
            if by_hand
            else [
                "main.py",
                "--config",
                str(self.config_file),
            ]
        )
        with patch("sys.argv", argv):
            main()

    @property
    def progress(self) -> Progress:
        return self.mocks["StatusReporter"].call_args.args[0]

    def assert_ended(self, status: ExperimentSessionStatus) -> None:
        self.assertEqual(
            self.cogmatrix_session.save_end.call_args.args[0], self.session.end_at
        )
        self.assertEqual(self.cogmatrix_session.save_end.call_args.args[1], status)
        start = self.cogmatrix_session.create_session.call_args_list[0]
        self.assertEqual(start.kwargs["attempts"], 1)
        if status is ExperimentSessionStatus.completed:
            self.mocks["complete"].assert_called_once_with(
                self.cogmatrix_session, ANY, self.progress
            )
        else:
            self.mocks["complete"].assert_not_called()
            self.mocks["complete_aborted"].assert_called_once_with(
                self.cogmatrix_session, self.progress
            )

    def step_names(self) -> list[str]:
        return [now.step.name for now in self.progress.steps]

    def step(self, name: str) -> StepProgress:
        return next(now for now in self.progress.steps if now.step.name == name)

    def assert_failed(self, name: str, reason: str) -> None:
        step = self.step(name)
        self.assertEqual((step.state, step.reason), ("failed", reason))


class RemoteRunTests(MainTests):
    def test_a_run_from_cogmote_reports_everywhere(self) -> None:
        self.run_main()

        self.init_gameloop.assert_called_once_with(self.scenes, SESSION, HARDWARE)
        self.mocks["notify_ready"].assert_called_once_with()
        self.mocks["notify_failed"].assert_not_called()
        self.remote_control.connect.assert_called_once_with()
        self.status.show_running.assert_called_once_with(self.session)
        self.status.clear_summary.assert_called_once_with()
        self.mocks["TrialPublisher"].assert_called_once_with(self.session)
        self.mocks["RemoteControl"].assert_called_once_with(self.game.commands)
        self.game.play.assert_called_once_with(
            trial_publisher=self.trial_publisher, remote_control=self.remote_control
        )
        record = self.mocks["PendingSession"].call_args.args[1]
        self.assertEqual(
            record,
            SessionRecord(
                experiment="task",
                endpoint="https://matrix.example/api/graphql",
                repository_id=REPOSITORY,
                subject_ids=(MIRA,),
                code=CODE,
                started_at=START,
                title="rig-3 session 7",
                session_id=record.session_id,  # made at random
            ),
        )

        self.assertEqual(
            self.step_names(),
            [
                "send_report",
                "end_session",
                "prepare_results",
            ],
        )
        configs = self.cogmatrix_session.directory / "subject-configs.json"
        self.assertEqual(
            self.mocks["queue_files"].call_args.args[1],
            {
                "session.json": self.data / SNAPSHOT,
                "subject-configs.json": configs,
            },
        )
        self.assertEqual(
            json.loads(configs.read_text()),
            {str(MIRA): SUBJECT.config.model_dump(mode="json")},
        )
        self.assert_ended(ExperimentSessionStatus.completed)
        self.mocks["export_camera_video"].assert_not_called()
        self.status.publish_summary.assert_called_once_with(
            self.mocks["summarize"].return_value
        )
        self.mocks["build_session_report"].assert_called_once_with(
            self.session, self.game.mxbiflow.trials, "task", device_name="local"
        )
        report = self.step("send_report")
        self.assertEqual((report.state, report.url), ("done", "https://mote/r/1"))
        self.reporter.close.assert_called_once_with()
        self.mocks["CameraRecording"].assert_not_called()
        self.mocks["send_crash_report"].assert_not_called()

    def test_the_device_is_finishing_until_main_returns(self) -> None:
        def after() -> None:
            self.window.count_down.assert_not_called()
            self.reporter.close.assert_not_called()

        self.run_main(after=after)

        # One window and one list of steps for both services.
        self.window.show.assert_called()
        self.mocks["open_run_end_window"].assert_called_once()
        self.mocks["StatusReporter"].assert_called_once()
        self.window.count_down.assert_called_once_with()
        self.window.close.assert_called_once_with()
        self.reporter.close.assert_called_once_with()

    def test_cogmote_is_disconnected_before_the_summary(self) -> None:
        def publish_summary(_: object) -> None:
            self.status.clear_summary.assert_called_once_with()
            self.trial_publisher.close.assert_called_once_with()
            self.remote_control.close.assert_called_once_with()

        self.status.publish_summary.side_effect = publish_summary

        self.run_main()

        self.status.publish_summary.assert_called_once()
        self.status.clear_summary.assert_called_once_with()

    def test_a_crash_while_playing_disconnects_cogmote(self) -> None:
        self.game.play.side_effect = RuntimeError("boom")

        with self.assertRaisesRegex(RuntimeError, "boom"):
            self.run_main()

        self.trial_publisher.close.assert_called_once_with()
        self.remote_control.close.assert_called_once_with()

    def test_without_the_window_only_cogmote_shows_the_steps(self) -> None:
        self.run_main(shows_progress=False)

        self.mocks["open_run_end_window"].assert_not_called()

        self.status.publish_summary.assert_called_once()
        self.assert_ended(ExperimentSessionStatus.completed)
        self.reporter.close.assert_called_once_with()

    def test_a_crash_without_the_window_is_shown_failed(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "late"):
            self.run_main(
                shows_progress=False, after=Mock(side_effect=RuntimeError("late"))
            )

        self.assert_failed("run", "the run crashed; see the crash report")

    def test_the_device_is_finishing_before_the_camera_stops(self) -> None:
        self.write_config(RECORDED)

        def stop(*_: object, **__: object) -> None:
            self.mocks["StatusReporter"].assert_called_once()
            self.mocks["open_run_end_window"].assert_called_once()

        self.camera.stop.side_effect = stop

        self.run_main()

        self.camera.stop.assert_called_once()

    def test_the_animals_and_experimenter_go_to_the_rigs_database(self) -> None:
        self.run_main()

        self.assertEqual(
            json.loads(get_database_path().read_text())["animals"], {"t1": "Mira"}
        )

    def test_systemd_is_told_once_everything_is_open(self) -> None:
        self.camera.start.side_effect = lambda: self.mocks[
            "notify_ready"
        ].assert_not_called()
        self.write_config(RECORDED)

        self.run_main()

        self.camera.start.assert_called_once_with()
        self.mocks["notify_ready"].assert_called_once_with()

    def test_signed_in_configuration_does_not_enable_recording(self) -> None:
        self.mocks["run_rig_wizard"].return_value = SavedToCogmote(SESSION)

        self.run_main(by_hand=True)

        self.status.show_running.assert_not_called()
        self.mocks["PendingSession"].assert_not_called()

    def test_without_send_report_no_report_is_sent(self) -> None:
        self.session.config = SESSION.model_copy(update={"send_report": False})
        self.run_main()

        self.mocks["send_session_report"].assert_not_called()
        self.assertNotIn("send_report", self.step_names())

    def test_a_failed_step_does_not_stop_the_next_ones(self) -> None:

        self.mocks["send_session_report"].side_effect = ConnectionError("offline")

        self.run_main()

        self.assert_ended(ExperimentSessionStatus.completed)
        self.assert_failed("send_report", "offline")
        self.reporter.close.assert_called_once_with()

    def test_the_camera_is_recorded_when_configured(self) -> None:
        self.write_config(RECORDED)
        video = CameraVideo(
            segments=[], stopped=START, captions=[], capture_latency=timedelta()
        )
        self.camera.stop.return_value = video
        self.game.mxbiflow.trials = [
            TrialMark(
                at=START,
                animal="Kiwi",
                stage="detect",
                level=2,
                trial_id=1,
                correct=True,
            )
        ]

        self.run_main()

        self.camera.stop.assert_called_once_with(
            [Caption(START, "trial 1 | Kiwi | detect@2 | correct")],
            capture_latency=timedelta(milliseconds=40),
        )
        self.assertEqual(
            SessionData.load(self.cogmatrix_session.directory).camera_video, video
        )
        self.mocks["export_camera_video"].assert_called_once_with(
            self.cogmatrix_session, ANY, self.progress
        )
        self.assertEqual(
            self.step_names()[-3:],
            ["end_session", "prepare_results", "export_recording"],
        )


class UnrecordedRunTests(MainTests):
    def test_without_cogmatrix_no_session_is_created(self) -> None:
        with patch.dict(os.environ, {"COGMATRIX_DEVICE_CLIENT_ID": ""}):
            self.run_main(records=False)

        self.mocks["PendingSession"].assert_not_called()
        self.assertEqual(self.step_names(), ["send_report"])

    def test_unrecorded_run_needs_no_device_credentials(self) -> None:
        self.write_config(SESSION)
        with patch.dict(os.environ, {"COGMATRIX_DEVICE_CLIENT_ID": ""}):
            self.run_main(records=False)
        self.mocks["PendingSession"].assert_not_called()
        self.assertEqual(self.step_names(), ["send_report"])

    def test_the_camera_exports_into_the_data_directory(self) -> None:
        self.write_config(RECORDED)
        video = self.camera.stop.return_value = Mock(segments=[])
        self.session.absolute_data_path = Path("/data/20261216/7")

        self.run_main(records=False)

        self.mocks["export_with_progress"].assert_called_once_with(
            video, Path("/data/20261216/7/camera"), self.progress
        )
        self.assertIn("export_recording", self.step_names())

    def test_a_failed_export_is_shown_and_not_raised(self) -> None:
        self.write_config(RECORDED)
        self.camera.stop.return_value = Mock(segments=[])
        self.session.absolute_data_path = Path("/data")
        self.mocks["export_with_progress"].side_effect = OSError("disk full")

        self.run_main(records=False)

        self.assert_failed("export_recording", "disk full")


class RefusedRunTests(MainTests):
    def assert_refused(self, reason: str) -> None:
        with self.assertRaises(SystemExit) as raised:
            self.run_main()
        self.assertEqual(raised.exception.code, 1)
        self.mocks["notify_failed"].assert_called_once_with(reason)
        self.mocks["notify"].assert_called_once_with(
            "mxbiflow run not started", reason, severity="critical"
        )
        self.game.play.assert_not_called()
        self.mocks["notify_ready"].assert_not_called()
        self.mocks["send_crash_report"].assert_not_called()

    def test_a_missing_file(self) -> None:
        self.config_file.unlink()

        self.assert_refused(
            f"cannot read the configuration {self.config_file}: "
            "No such file or directory"
        )

        self.init_gameloop.assert_not_called()

    def test_a_configuration_that_does_not_fit(self) -> None:
        self.init_gameloop.side_effect = UnfitConfigError("unknown stages lost")

        self.assert_refused("unknown stages lost")

        self.status.show_running.assert_not_called()

    def test_a_run_start_cogmote_cannot_see(self) -> None:
        self.status.show_running.side_effect = CogmoteStatusError("no pid")

        self.assert_refused("no pid")

        self.mocks["PendingSession"].assert_not_called()
        self.mocks["StatusReporter"].assert_not_called()

    def assert_shown_failed(self, reason: str) -> None:
        """The device already showed the run, so it has to show that it failed."""
        self.assert_failed("run", reason)
        self.reporter.close.assert_called_once_with()

    def test_a_run_without_an_endpoint(self) -> None:
        with patch.dict(os.environ, COGMATRIX_ENDPOINT=""):
            self.assert_refused("recording requires local COGMATRIX_ENDPOINT")
        self.mocks["PendingSession"].assert_not_called()

    def test_no_git_does_not_block_registration(self) -> None:
        self.mocks["code_version"].side_effect = RuntimeError("not a repository")
        self.run_main()
        self.mocks["code_version"].assert_called_once_with(self.data)
        self.assertIsNone(self.mocks["PendingSession"].call_args.args[1].code)
        self.mocks["notify_ready"].assert_called_once()
        self.assert_ended(ExperimentSessionStatus.completed)

    def test_a_camera_that_cannot_record_ends_the_session(self) -> None:
        self.write_config(RECORDED)
        self.camera.start.side_effect = CameraStartError("MediaMTX refused")

        self.assert_refused("MediaMTX refused")

        self.assert_shown_failed("MediaMTX refused")
        self.assert_ended(ExperimentSessionStatus.aborted)


class CrashedRunTests(MainTests):
    def crash(self, error: BaseException) -> None:
        self.game.play.side_effect = error
        with self.assertRaises(type(error)):
            self.run_main()

    def test_a_crash_is_reported_and_its_data_stays_on_the_rig(self) -> None:
        self.write_config(RECORDED)
        self.camera.stop.return_value = VIDEO
        error = RuntimeError("boom")

        self.crash(error)

        self.mocks["send_crash_report"].assert_called_once_with(
            error, self.session, device_name="local"
        )
        self.assert_ended(ExperimentSessionStatus.aborted)
        self.mocks["export_with_progress"].assert_called_once_with(
            VIDEO, self.data / SNAPSHOT.parent / "camera", self.progress
        )
        self.assert_failed("run", "the run crashed; see the crash report")
        self.reporter.close.assert_called_once_with()

        self.mocks["notify_failed"].assert_not_called()

    def test_a_failed_device_is_named_in_cogmote(self) -> None:
        self.write_config(RECORDED)

        self.crash(DeviceFailed("the reward pump failed: no current"))

        self.mocks["send_crash_report"].assert_called_once()
        self.assert_failed("run", "the reward pump failed: no current")

    def test_a_main_that_does_not_finish_cogmote_is_a_crash(self) -> None:
        with self.assertRaisesRegex(RuntimeError, r"did not call cogmote\.finish"):
            self.run_main(records=False, finishes=False)

        self.mocks["send_crash_report"].assert_called_once()

    def test_a_main_that_does_not_finish_cogmatrix_is_a_crash(self) -> None:
        with self.assertRaisesRegex(RuntimeError, r"did not call cogmatrix\.finish"):
            self.run_main(finishes_cogmatrix=False)

        self.assert_ended(ExperimentSessionStatus.aborted)
        self.assertEqual(
            self.step_names(),
            [
                "send_report",
                "end_session",
                "run",
            ],
        )
        self.window.close.assert_called_once_with()
        self.reporter.close.assert_called_once_with()

    def test_a_crash_after_the_upload_keeps_the_finished_session(self) -> None:
        with self.assertRaisesRegex(RuntimeError, "late"):
            self.run_main(after=Mock(side_effect=RuntimeError("late")))

        self.assert_ended(ExperimentSessionStatus.completed)
        self.assertEqual(self.step_names()[-1], "run")
        self.reporter.close.assert_called_once_with()
        # The window stays for the game, without the countdown.
        self.window.count_down.assert_not_called()
        self.window.go_black.assert_called_once_with()
        self.window.close.assert_not_called()

    def test_ctrl_c_ends_the_run_as_a_crash(self) -> None:
        self.crash(KeyboardInterrupt())

        self.mocks["send_crash_report"].assert_called_once()
        self.reporter.close.assert_called_once_with()

    def test_a_camera_that_cannot_stop_still_shows_the_failure(self) -> None:
        self.write_config(RECORDED)
        self.camera.stop.side_effect = RuntimeError("no clock")

        self.crash(RuntimeError("boom"))

        self.reporter.close.assert_called_once_with()

    def test_a_crash_before_cogmote_is_open_is_told_to_systemd(self) -> None:
        with (
            patch.object(Configuration, "read", side_effect=RuntimeError("boom")),
            self.assertRaises(RuntimeError),
        ):
            self.run_main()

        self.mocks["notify_failed"].assert_called_once_with("RuntimeError: boom")
        self.mocks["notify"].assert_not_called()
        self.mocks["send_crash_report"].assert_not_called()


class LocalRunTests(MainTests):
    def assert_reports_nothing(self) -> None:
        self.mocks["notify_ready"].assert_not_called()
        self.mocks["notify_failed"].assert_not_called()
        for name in (
            "clear_trials",
            "CogmoteStatus",
            "PendingSession",
            "CameraRecording",
            "StatusReporter",
            "notify",
            "send_crash_report",
        ):
            self.mocks[name].assert_not_called()

    def test_a_run_by_hand_starts_from_the_experiments_file(self) -> None:
        LOCAL.write(get_run_config_path())

        self.run_main(by_hand=True)

        self.init_gameloop.assert_called_once_with(self.scenes, SESSION, HARDWARE)
        self.assertFalse(get_database_path().exists())  # it came from there
        self.show_summary.assert_called_once_with(self.game)
        self.assert_reports_nothing()

    def test_a_file_without_cogsoma_config_is_a_local_run(self) -> None:
        self.write_config(LOCAL)

        self.run_main()

        self.mocks["run_rig_wizard"].assert_not_called()
        self.assert_reports_nothing()

    def test_an_invalid_file_exits_1_without_a_notification(self) -> None:
        get_run_config_path().parent.mkdir(parents=True, exist_ok=True)
        get_run_config_path().write_text("{")

        with self.assertRaises(SystemExit) as raised:
            self.run_main(by_hand=True)

        self.assertEqual(raised.exception.code, 1)
        self.assert_reports_nothing()

    def test_a_crash_is_only_logged(self) -> None:
        self.write_config(LOCAL)
        self.game.play.side_effect = RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            self.run_main()

        self.assert_reports_nothing()

    def test_closing_the_panels_starts_nothing(self) -> None:
        self.mocks["run_rig_wizard"].return_value = None

        self.run_main(by_hand=True)

        self.init_gameloop.assert_not_called()


class FlagTests(unittest.TestCase):
    def test_only_managed_units_with_a_socket_notify(self) -> None:
        for managed in ("", "0", "1"):
            for socket in ("", "@test"):
                with (
                    self.subTest(managed=managed, socket=socket),
                    patch.dict(
                        os.environ, COGMOTE_MANAGED=managed, NOTIFY_SOCKET=socket
                    ),
                ):
                    self.assertEqual(
                        failures.managed_launch(), managed == "1" and bool(socket)
                    )

    def test_the_flags(self) -> None:
        self.assertEqual(parse_flags([]).config, None)
        self.assertEqual(parse_flags(["--config", "c.json"]).config, Path("c.json"))
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit):
            parse_flags(["--request", "req"])

    def test_the_command_line_is_the_default(self) -> None:
        with patch("sys.argv", ["main.py", "--config", "c.json"]):
            self.assertEqual(parse_flags().config, Path("c.json"))

    def test_help_lists_the_flags_and_exits(self) -> None:
        out = StringIO()
        with redirect_stdout(out), self.assertRaises(SystemExit) as raised:
            parse_flags(["--help"])

        self.assertEqual(raised.exception.code, 0)
        self.assertIn("--config", out.getvalue())
        self.assertNotIn("--request", out.getvalue())

    def test_an_unknown_flag_exits(self) -> None:
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as raised:
            parse_flags(["--unknown-option"])

        self.assertEqual(raised.exception.code, 2)


class LocalCliTests(MainTests):
    """The idle CLI uses the same launch path as a registered experiment."""

    def setUp(self) -> None:
        super().setUp()
        (self.data / "c.json").write_text(
            LOCAL.session.model_copy(update={"send_report": False}).model_dump_json()
        )
        for name, value in {
            "setup_logging": Mock(),
            "set_base_path": Mock(),
            "SceneManager": Mock(return_value=self.scenes),
            "init_gameloop": self.init_gameloop,
            "show_summary": self.show_summary,
            "run_wizard": Mock(return_value=False),
        }.items():
            patcher = patch.object(
                launch if name in ("init_gameloop", "show_summary") else local_cli,
                name,
                value,
            )
            patcher.start()
            self.addCleanup(patcher.stop)

    def test_a_run_from_a_file(self) -> None:
        local_cli.main(["--config", str(self.data / "c.json")])

        self.init_gameloop.assert_called_once_with(
            self.scenes,
            SESSION.model_copy(update={"send_report": False}),
            HARDWARE,
            experiment="Idle",
            config_path=self.config_file,
        )
        self.game.play.assert_called_once_with(
            trial_publisher=self.trial_publisher, remote_control=self.remote_control
        )
        self.show_summary.assert_called_once_with(self.game)

    def test_closing_the_panels_starts_nothing(self) -> None:
        local_cli.main([])

        self.init_gameloop.assert_not_called()

    def test_a_configuration_from_cogmote_is_refused(self) -> None:
        (self.data / "c.json").write_text(
            json.dumps({"configuration": SESSION.model_dump(mode="json")})
        )

        with self.assertRaises(SystemExit) as raised:
            local_cli.main(["--config", str(self.data / "c.json")])

        self.assertEqual(raised.exception.code, 1)
        self.init_gameloop.assert_not_called()

    def test_schema_has_no_remote_section(self) -> None:
        out = StringIO()
        with redirect_stdout(out):
            local_cli.main(["schema"])

        self.assertEqual(
            set(json.loads(out.getvalue())["properties"]),
            set(SessionConfig.model_fields),
        )


class LauncherTests(MainTests):
    def run_request(self, config: SessionConfig) -> None:
        from mxbiflow.cogsoma import run_experiment

        self.write_config(config)
        self.session.config = config
        self.session.snapshot_path = SNAPSHOT
        self.session.animal_data_path.return_value = Path("Mira") / SNAPSHOT.parent
        with (
            patch.dict(os.environ, COGMOTE_MANAGED="1", NOTIFY_SOCKET="@test"),
            patch("mxbiflow.cogsoma.launch.init_gameloop", self.init_gameloop),
        ):
            run_experiment(
                self.scenes, start.RunFlags(config=self.config_file), experiment="task"
            )

    def test_same_file_controls_both_local_and_managed_runs(self) -> None:
        for managed in (False, True):
            with (
                self.subTest(managed=managed),
                patch.dict(
                    os.environ,
                    COGMOTE_MANAGED="1" if managed else "0",
                    NOTIFY_SOCKET="@test",
                ),
                patch.object(launch, "init_gameloop", self.init_gameloop),
                patch.object(launch, "show_summary") as summary,
            ):
                self.game.reset_mock()
                self.remote_control.reset_mock()
                launch.run_experiment(
                    self.scenes,
                    start.RunFlags(config=self.config_file),
                    experiment="task",
                )
                self.remote_control.connect.assert_called_once()
                self.game.play.assert_called_once_with(
                    trial_publisher=self.trial_publisher,
                    remote_control=self.remote_control,
                )
                self.assertEqual(self.mocks["notify_ready"].called, managed)
                self.assertEqual(summary.called, not managed)

    def test_all_switches_are_independent(self) -> None:
        from itertools import product

        for video, report, matrix in product((False, True), repeat=3):
            with self.subTest(video=video, report=report, matrix=matrix):
                for mock in self.mocks.values():
                    mock.reset_mock()
                self.cogmatrix_session.directory = (
                    self.data / f"pending-{video}-{report}-{matrix}"
                )
                self.camera.stop.return_value = VIDEO
                config = SESSION.model_copy(
                    update={
                        "record_video": video,
                        "send_report": report,
                        "cogmatrix": MATRIX.model_copy(update={"enabled": matrix}),
                    }
                )
                self.run_request(config)
                self.assertEqual(self.camera.start.called, video)
                self.assertEqual(self.mocks["PendingSession"].called, matrix)
                self.assertEqual(self.mocks["send_session_report"].called, report)
                self.mocks["notify_ready"].assert_called_once()
                self.assertEqual(
                    self.init_gameloop.call_args.kwargs["config_path"], self.config_file
                )
                self.assertEqual(
                    SessionConfig.model_validate_json(self.config_file.read_bytes()),
                    config,
                )

    def test_report_without_receipt_is_not_success(self) -> None:
        from mxbiflow.cogsoma.cogmote.session_report import (
            SessionReport,
            send_session_report,
        )

        with patch("mxbiflow.cogsoma.cogmote.session_report.Reports") as reports:
            send = reports.return_value.__enter__.return_value.send
            send.return_value = None
            with self.assertRaisesRegex(RuntimeError, "unconfirmed"):
                send_session_report(SessionReport("task", "summary", []))
            send.assert_called_once()

    def test_request_without_context_never_writes_back(self) -> None:
        self.run_request(SESSION.model_copy(update={"send_report": False}))
        self.mocks["PendingSession"].assert_not_called()
        self.game.play.assert_called_once()

    def test_no_ready_on_failed_registration(self) -> None:
        config = SESSION.model_copy(update={"cogmatrix": MATRIX})
        self.cogmatrix_session.create_session.side_effect = TimeoutError("offline")
        with self.assertRaises(RunRefused):
            self.run_request(config)
        self.game.accept.assert_not_called()
        self.game.play.assert_not_called()
        self.mocks["notify_ready"].assert_not_called()

    def test_camera_stop_failure_preserves_completed_session(self) -> None:
        self.camera.stop.side_effect = RuntimeError("camera down")
        self.run_request(
            SESSION.model_copy(update={"record_video": True, "cogmatrix": MATRIX})
        )
        self.assert_ended(ExperimentSessionStatus.completed)
        self.assert_failed("stop_recording", "camera down")
        self.mocks["notify_ready"].assert_called_once()
        self.mocks["notify_failed"].assert_not_called()

    def test_camera_failure_before_ready(self) -> None:
        self.camera.start.side_effect = CameraStartError("offline")
        with self.assertRaises(RunRefused):
            self.run_request(RECORDED)
        self.mocks["notify_ready"].assert_not_called()

    def test_hardware_lock_covers_play(self) -> None:
        from mxbiflow.core.hardware import read_hardware

        def busy(**kwargs: object) -> None:
            with self.assertRaisesRegex(RunRefused, "busy"):
                save_hardware(HARDWARE, read_hardware()[1])

        self.game.play.side_effect = busy
        self.run_request(FROM_COGMOTE)
        self.game.play.assert_called_once()
        save_hardware(HARDWARE, read_hardware()[1])


class CliTests(unittest.TestCase):
    @patch.object(cli, "setup_logging")
    @patch("mxbiflow.cogsoma.launch.load_config", return_value=None)
    def test_run_passes_its_configuration_file(
        self, load_config: Mock, _setup_logging: Mock
    ) -> None:
        cli.main(["run", "--config", "c.json"])
        cli.main(["--config", "c.json"])
        cli.main(["run"])
        cli.main([])

        self.assertEqual(
            [call.args[1] for call in load_config.call_args_list],
            [Path("c.json"), Path("c.json"), None, None],
        )

    def test_schema_prints_json_without_a_run(self) -> None:
        out = StringIO()
        with redirect_stdout(out):
            cli.main(["schema"])

        self.assertEqual(
            set(json.loads(out.getvalue())["properties"]),
            set(SessionConfig.model_fields),
        )

    def test_help_lists_the_commands_and_flags(self) -> None:
        out = StringIO()
        with redirect_stdout(out):
            cli.main(["--help"])

        for name in ("run", "schema", "--config"):
            self.assertIn(name, out.getvalue())


if __name__ == "__main__":
    unittest.main()
