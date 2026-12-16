import json
import tempfile
import unittest
from contextlib import redirect_stderr, redirect_stdout
from datetime import timedelta
from io import StringIO
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch
from uuid import UUID

from subjects import make_subject

from mxbiflow import __main__ as cli
from mxbiflow import local_run, run
from mxbiflow.bootstrap import RunConfig
from mxbiflow.cogsoma import run as cogsoma_run
from mxbiflow.cogsoma.archive.camera_recording import CameraStartError
from mxbiflow.cogsoma.config.cogmote_config import CogMatrixTarget, CogmoteConfigError
from mxbiflow.cogsoma.dto.cogmatrix import CogMatrixSession
from mxbiflow.cogsoma.dto.cogmote import OperatorIdentity
from mxbiflow.cogsoma.report.run_end import CogmoteStatusError, RunEndStep
from mxbiflow.cogsoma.rig import SavedLocally, SavedToCogmote
from mxbiflow.core.config_store import InvalidConfigError
from mxbiflow.core.configuration import Configuration
from mxbiflow.core.path import set_base_path
from mxbiflow.driver import MXBIModel
from mxbiflow.models.session import RecordRef, SessionConfig
from mxbiflow.scene import SceneManager

COGMATRIX_SESSION = CogMatrixSession()
FROM_FILE = ["--config", "config.json"]
PROTOCOL = UUID(int=1)
REPOSITORY = UUID(int=2)
MIRA = UUID(int=3)

HARDWARE = MXBIModel.model_validate(
    {
        "rewarders": [{"type": "mock", "enabled": True}],
        "detectors": [{"type": "mock", "enabled": True}],
    }
)


def from_cogmote(device_name: str) -> Configuration:
    return Configuration(
        session=SessionConfig(
            protocol=RecordRef(id=str(PROTOCOL)),
            repository=RecordRef(id=str(REPOSITORY)),
            subjects=(make_subject("Mira", "t1", id=str(MIRA)),),
            unknown_animal_as="Mira",
        ),
        hardware=HARDWARE,
        cogmote={
            "configuration_id": "c1",
            "device_name": device_name,
            "cogmatrix_url": "https://matrix.example/api/graphql",
            "operator": {"issuer": "https://id.example", "subject": "u1"},
        },
    )


FILE_CONFIG = from_cogmote("from the file")
SAVED_CONFIG = from_cogmote("from the panels")
LOCAL_CONFIG = Configuration(session=SessionConfig(), hardware=HARDWARE)


class RunExperimentTests(unittest.TestCase):
    def setUp(self) -> None:
        self.session = Mock()
        self.session.config.record_camera = False
        self.session.config.capture_latency_ms = 40
        self.game = Mock()
        context: list[Mock] = []

        def init_gameloop(_scene_manager: object, _config: Mock, _max_fps: int) -> Mock:
            context.append(Mock(session=self.session))
            return self.game

        def get_mxbiflow() -> Mock:
            if not context:
                raise RuntimeError("MXBIFlow not initialized")
            return context[0]

        mocks = {
            name: Mock(**kwargs)
            for name, kwargs in {
                "init_gameloop": {"side_effect": init_gameloop},
                "get_mxbiflow": {"side_effect": get_mxbiflow},
                "run_rig_wizard": {"return_value": SavedLocally()},
                "SubjectWriteBack": {},
                "notify_ready": {},
                "notify_failed": {},
                "deliver_session_report": {"return_value": "https://mote/r/1"},
                "build_session_report": {},
                "experiment_name": {"return_value": "task"},
                "CogmoteStatus": {},
                "run_summary": {},
                "RunEnd": {},
                "show_run_end": {"side_effect": lambda _s, work, **_kw: work()},
                "send_crash_report": {},
                "notify": {},
                "CogMatrixSync": {},
                "clear_trials": {},
                "CameraRecording": {},
                "signal": {},
                "Thread": {},
            }.items()
        }
        # Each adapter gets the mocks of the names it uses.
        self.patches = [
            patch.object(module, name, mock)
            for module in (run, cogsoma_run, local_run)
            for name, mock in mocks.items()
            if hasattr(module, name)
        ]
        for p in self.patches:
            p.start()
        self.mocks = mocks
        self.cogmatrix = self.mocks["CogMatrixSync"].return_value
        self.camera = self.mocks["CameraRecording"].return_value
        self.cogmote = self.mocks["CogmoteStatus"].return_value
        self.steps = self.mocks["RunEnd"].return_value
        self.read = self.patch_configuration("read", return_value=FILE_CONFIG)
        self.write = self.patch_configuration("write")
        self.write_back = self.mocks["SubjectWriteBack"].return_value
        self.configs = self.write_back.configs.return_value

    def patch_configuration(self, method: str, **kwargs: Any) -> Mock:
        patcher = patch.object(Configuration, method, **kwargs)
        self.addCleanup(patcher.stop)
        return patcher.start()

    def played(self) -> RunConfig:
        """The configuration the game loop was built with."""
        return self.mocks["init_gameloop"].call_args.args[1]

    def tearDown(self) -> None:
        for p in self.patches:
            p.stop()

    def test_a_run_from_cogmote_reports_everywhere(self) -> None:
        run.run_experiment(
            SceneManager(), argv=FROM_FILE, cogmatrix_session=COGMATRIX_SESSION
        )

        self.assertIs(self.played().session, FILE_CONFIG.session)
        self.assertIs(self.played().hardware, FILE_CONFIG.hardware)
        self.assertEqual(self.played().device_name, "from the file")
        self.assertTrue(self.played().uploads_results)
        self.game.play.assert_called_once_with()
        self.mocks["notify_ready"].assert_called_once_with()
        self.mocks["notify_failed"].assert_not_called()
        self.mocks["SubjectWriteBack"].assert_called_once_with(
            configuration_id="c1", subject_ids={"Mira": str(MIRA)}
        )
        self.mocks["clear_trials"].assert_called_once_with()
        self.mocks["Thread"].assert_called_once_with(
            target=self.cogmatrix.retry_pending, name="cogmatrix-retry", daemon=True
        )
        self.cogmatrix.start.assert_called_once_with(
            self.session,
            COGMATRIX_SESSION,
            target=CogMatrixTarget(
                url="https://matrix.example/api/graphql",
                operator=OperatorIdentity(issuer="https://id.example", subject="u1"),
                protocol_id=PROTOCOL,
                repository_id=REPOSITORY,
                subject_ids=(MIRA,),
            ),
        )
        self.cogmote.run_started.assert_called_once_with(self.session)
        # The configurations go back to cogmote first, then to CogMatrix (#307).
        self.write_back.configs.assert_called_once_with(self.session)
        self.write_back.send.assert_called_once_with(self.configs)
        self.assertEqual(
            self.mocks["RunEnd"].call_args.args[0][0], RunEndStep.WRITE_BACK
        )
        self.steps.done.assert_any_call(RunEndStep.WRITE_BACK)
        self.cogmatrix.finish.assert_called_once_with(
            self.session,
            camera_video=None,
            subject_configs=self.configs,
            steps=self.steps,
        )
        self.mocks["CameraRecording"].assert_not_called()
        self.write.assert_not_called()
        self.mocks["send_crash_report"].assert_not_called()
        self.steps.close.assert_called_once_with()

    def test_without_a_cogmatrix_session_none_is_created(self) -> None:
        run.run_experiment(SceneManager(), argv=FROM_FILE)

        self.assertFalse(self.played().uploads_results)
        self.cogmatrix.start.assert_not_called()
        self.game.play.assert_called_once_with()

    def test_the_camera_without_a_cogmatrix_session_exports_into_the_data_directory(
        self,
    ) -> None:
        self.session.config.record_camera = True
        self.cogmatrix.has_session = False
        recorded = Mock(segments=[])
        self.camera.stop.return_value = recorded
        with tempfile.TemporaryDirectory() as tmp:
            self.session.absolute_data_path = Path(tmp)
            with patch.object(cogsoma_run, "export_recording") as export:
                run.run_experiment(SceneManager(), argv=FROM_FILE)

        self.camera.start.assert_called_once_with()
        self.cogmatrix.finish.assert_not_called()
        self.assertEqual(export.call_args.args, (recorded, Path(tmp) / "camera"))
        self.assertIn(
            RunEndStep.EXPORT_RECORDING, self.mocks["RunEnd"].call_args.args[0]
        )
        self.steps.done.assert_any_call(RunEndStep.EXPORT_RECORDING)

    def test_a_failed_local_export_is_shown_and_not_raised(self) -> None:
        self.session.config.record_camera = True
        self.cogmatrix.has_session = False
        self.camera.stop.return_value = Mock(segments=[])
        self.session.absolute_data_path = Path("/nonexistent")
        with patch.object(
            cogsoma_run, "export_recording", side_effect=OSError("disk full")
        ):
            run.run_experiment(SceneManager(), argv=FROM_FILE)

        self.steps.fail.assert_called_once_with(
            [RunEndStep.EXPORT_RECORDING], "disk full", retry=False
        )

    def test_a_run_start_cogmote_cannot_see_refuses_the_run(self) -> None:
        self.cogmote.run_started.side_effect = CogmoteStatusError("no pid")

        with self.assertRaises(SystemExit) as raised:
            run.run_experiment(
                SceneManager(),
                argv=FROM_FILE,
                cogmatrix_session=COGMATRIX_SESSION,
            )

        self.assertEqual(raised.exception.code, 1)
        self.mocks["notify"].assert_called_once_with(
            "mxbiflow run not started", "no pid", severity="critical"
        )
        self.cogmatrix.start.assert_not_called()
        self.game.play.assert_not_called()
        self.mocks["notify_ready"].assert_not_called()
        self.mocks["notify_failed"].assert_called_once_with("no pid")
        self.mocks["send_crash_report"].assert_not_called()

    def test_a_camera_that_cannot_record_ends_the_session_and_refuses(self) -> None:
        self.session.config.record_camera = True
        self.camera.start.side_effect = CameraStartError("MediaMTX refused")

        with self.assertRaises(SystemExit):
            run.run_experiment(
                SceneManager(),
                argv=FROM_FILE,
                cogmatrix_session=COGMATRIX_SESSION,
            )

        self.session.end.assert_called_once_with()
        self.cogmatrix.finish.assert_called_once_with(self.session, aborted=True)
        self.steps.fail.assert_called_once_with(
            [RunEndStep.RUN], "MediaMTX refused", retry=False
        )
        self.steps.close.assert_called_once_with()
        self.mocks["notify"].assert_called_once_with(
            "mxbiflow run not started", "MediaMTX refused", severity="critical"
        )
        self.game.play.assert_not_called()
        self.mocks["send_crash_report"].assert_not_called()

    def test_a_run_cogmatrix_cannot_record_ends_the_status_and_refuses(self) -> None:
        self.session.config.record_camera = True
        self.cogmatrix.start.side_effect = CogmoteConfigError("no git version")

        with self.assertRaises(SystemExit) as raised:
            run.run_experiment(
                SceneManager(),
                argv=FROM_FILE,
                cogmatrix_session=COGMATRIX_SESSION,
            )

        self.assertEqual(raised.exception.code, 1)
        self.session.end.assert_called_once_with()
        self.steps.fail.assert_called_once_with(
            [RunEndStep.RUN], "no git version", retry=False
        )
        self.steps.close.assert_called_once_with()
        self.mocks["notify"].assert_called_once_with(
            "mxbiflow run not started", "no git version", severity="critical"
        )
        self.camera.start.assert_not_called()
        self.game.play.assert_not_called()
        self.mocks["send_crash_report"].assert_not_called()

    def test_a_local_run_reports_nothing(self) -> None:
        self.session.send_email = True
        self.cogmatrix.has_session = False
        self.session.config.record_camera = True
        self.session.subjects.return_value = ()
        self.read.return_value = LOCAL_CONFIG
        set_base_path(Path("/experiment"))

        run.run_experiment(SceneManager(), argv=[])

        self.mocks["run_rig_wizard"].assert_called_once()
        self.read.assert_called_once_with(Path("/experiment/config/run.json"))
        self.assertIs(self.played().session, LOCAL_CONFIG.session)
        self.mocks["SubjectWriteBack"].assert_not_called()
        for name in (
            "clear_trials",
            "CogmoteStatus",
            "Thread",
            "CameraRecording",
            "deliver_session_report",
        ):
            self.mocks[name].assert_not_called()
        self.mocks["CogMatrixSync"].assert_not_called()
        self.mocks["RunEnd"].assert_not_called()
        self.write.assert_called_once_with(Path("/experiment/config/run.json"))

    def test_a_file_without_a_cogmote_section_is_a_local_run(self) -> None:
        self.session.subjects.return_value = ()
        self.read.return_value = LOCAL_CONFIG

        run.run_experiment(SceneManager(), argv=FROM_FILE)

        self.mocks["run_rig_wizard"].assert_not_called()
        self.mocks["CogMatrixSync"].assert_not_called()
        self.mocks["CogmoteStatus"].assert_not_called()
        self.write.assert_called_once_with(Path("config.json"))

    def test_an_invalid_local_file_exits_1_without_a_notification(self) -> None:
        self.read.side_effect = InvalidConfigError("none")

        with self.assertRaises(SystemExit):
            run.run_experiment(SceneManager(), argv=[])

        self.mocks["notify"].assert_not_called()
        self.mocks["init_gameloop"].assert_not_called()

    def test_a_configuration_that_does_not_fit_the_experiment_is_refused(self) -> None:
        lost = make_subject("Mira", "t1", stage="lost", id=str(MIRA))
        self.read.return_value = FILE_CONFIG.model_copy(
            update={
                "session": FILE_CONFIG.session.model_copy(update={"subjects": (lost,)})
            }
        )

        with self.assertRaises(SystemExit):
            run.run_experiment(SceneManager(), argv=FROM_FILE)

        reason = "unknown stages lost; this experiment registers idle"
        self.mocks["notify_failed"].assert_called_once_with(reason)
        self.mocks["notify"].assert_called_once_with(
            "mxbiflow run not started", reason, severity="critical"
        )
        self.mocks["init_gameloop"].assert_not_called()

    def test_a_run_signed_in_at_the_rig_is_a_run_from_cogmote(self) -> None:
        self.mocks["run_rig_wizard"].return_value = SavedToCogmote(SAVED_CONFIG)
        run.run_experiment(SceneManager(), argv=[], cogmatrix_session=COGMATRIX_SESSION)

        self.mocks["run_rig_wizard"].assert_called_once()
        self.read.assert_not_called()
        self.assertEqual(self.played().device_name, "from the panels")
        self.cogmatrix.start.assert_called_once()
        self.mocks["CogmoteStatus"].return_value.run_started.assert_called_once_with(
            self.session
        )
        self.game.play.assert_called_once_with()

    def test_rejected_wizard_starts_nothing(self) -> None:
        self.mocks["run_rig_wizard"].return_value = None

        run.run_experiment(SceneManager(), argv=[])

        self.read.assert_not_called()
        self.mocks["init_gameloop"].assert_not_called()

    def test_headless_run_skips_the_wizard_and_dialogs(self) -> None:
        run.run_experiment(
            SceneManager(), argv=FROM_FILE, cogmatrix_session=COGMATRIX_SESSION
        )

        self.mocks["run_rig_wizard"].assert_not_called()
        self.game.play.assert_called_once_with()
        self.cogmote.publish_summary.assert_called_once_with(
            self.mocks["run_summary"].return_value
        )
        self.mocks["build_session_report"].assert_called_once_with(
            self.session, self.mocks["get_mxbiflow"]().trials, "task"
        )
        self.mocks["deliver_session_report"].assert_called_once_with(
            self.mocks["build_session_report"].return_value
        )
        self.steps.done.assert_any_call(RunEndStep.SEND_REPORT, url="https://mote/r/1")

    def test_without_send_email_no_report_is_sent(self) -> None:
        self.session.send_email = False

        run.run_experiment(
            SceneManager(), argv=FROM_FILE, cogmatrix_session=COGMATRIX_SESSION
        )

        self.mocks["deliver_session_report"].assert_not_called()
        names = self.mocks["RunEnd"].call_args.args[0]
        self.assertEqual(
            names,
            [RunEndStep.WRITE_BACK, RunEndStep.END_SESSION, RunEndStep.UPLOAD_RESULTS],
        )

    def test_a_failed_report_is_a_failed_step(self) -> None:
        self.session.send_email = True
        self.mocks["deliver_session_report"].side_effect = ConnectionError("offline")

        run.run_experiment(
            SceneManager(), argv=FROM_FILE, cogmatrix_session=COGMATRIX_SESSION
        )

        self.steps.fail.assert_called_once_with(
            [RunEndStep.SEND_REPORT], "offline", retry=False
        )
        self.steps.close.assert_called_once_with()

    def test_a_missing_config_file_is_notified_and_exits_1(self) -> None:
        self.read.side_effect = InvalidConfigError("cannot read /nowhere/c.json")
        with self.assertRaises(SystemExit) as raised:
            run.run_experiment(SceneManager(), argv=["--config", "/nowhere/c.json"])

        self.assertEqual(raised.exception.code, 1)
        self.mocks["notify"].assert_called_once_with(
            "mxbiflow run not started",
            "cannot read /nowhere/c.json",
            severity="critical",
        )
        self.mocks["notify_failed"].assert_called_once_with(
            "cannot read /nowhere/c.json"
        )
        self.mocks["run_rig_wizard"].assert_not_called()
        self.mocks["init_gameloop"].assert_not_called()

    def test_a_crash_before_the_run_exists_is_reported(self) -> None:
        self.read.side_effect = RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            run.run_experiment(SceneManager(), argv=FROM_FILE)

        error, session = self.mocks["send_crash_report"].call_args.args
        self.assertIsInstance(error, RuntimeError)
        self.assertIsNone(session)
        self.mocks["notify_failed"].assert_called_once_with("RuntimeError: boom")

    def test_unusable_config_is_notified_and_exits_1(self) -> None:
        self.read.return_value = FILE_CONFIG.model_copy(
            update={
                "session": FILE_CONFIG.session.model_copy(update={"protocol": None})
            }
        )

        with self.assertRaises(SystemExit) as raised:
            run.run_experiment(
                SceneManager(),
                argv=FROM_FILE,
                cogmatrix_session=COGMATRIX_SESSION,
            )

        self.assertEqual(raised.exception.code, 1)
        self.mocks["notify"].assert_called_once_with(
            "mxbiflow run not started",
            "cannot record the run in CogMatrix: choose a protocol in cogmote",
            severity="critical",
        )
        self.mocks["init_gameloop"].assert_not_called()
        self.mocks["send_crash_report"].assert_not_called()

    def test_a_refused_write_back_is_a_failed_step_and_not_attached(self) -> None:
        self.write_back.send.side_effect = RuntimeError("not current")

        run.run_experiment(
            SceneManager(), argv=FROM_FILE, cogmatrix_session=COGMATRIX_SESSION
        )

        self.steps.fail.assert_any_call(
            [RunEndStep.WRITE_BACK], "not current", retry=False
        )
        self.cogmatrix.finish.assert_called_once_with(
            self.session, camera_video=None, subject_configs=None, steps=self.steps
        )

    def test_ctrl_c_during_play_ends_the_run_as_a_crash(self) -> None:
        self.game.play.side_effect = KeyboardInterrupt

        with self.assertRaises(KeyboardInterrupt):
            run.run_experiment(SceneManager(), argv=FROM_FILE)

        self.mocks["send_crash_report"].assert_called_once()
        self.steps.close.assert_called_once_with()
        self.mocks["init_gameloop"].assert_called_once()

    def test_a_crashed_run_writes_nothing_back(self) -> None:
        self.game.play.side_effect = RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            run.run_experiment(SceneManager(), argv=FROM_FILE)

        self.write_back.send.assert_not_called()
        # The run was already reported as started.
        self.mocks["notify_failed"].assert_not_called()

    def test_crash_is_reported_with_the_session(self) -> None:
        self.game.play.side_effect = RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            run.run_experiment(
                SceneManager(),
                argv=FROM_FILE,
                cogmatrix_session=COGMATRIX_SESSION,
            )

        error, session = self.mocks["send_crash_report"].call_args.args
        self.assertIsInstance(error, RuntimeError)
        self.assertIs(session, self.session)
        self.cogmatrix.finish.assert_called_once_with(
            self.session, aborted=True, camera_video=None, steps=self.steps
        )
        self.steps.fail.assert_called_once_with(
            [RunEndStep.RUN], "the run crashed; see the crash report", retry=False
        )

    def test_camera_is_recorded_when_configured(self) -> None:
        self.session.config.record_camera = True
        self.camera.stop.return_value = "recorded"

        run.run_experiment(
            SceneManager(), argv=FROM_FILE, cogmatrix_session=COGMATRIX_SESSION
        )

        self.camera.start.assert_called_once_with()
        trials = self.mocks["get_mxbiflow"]().trials
        self.camera.stop.assert_called_once_with(
            trials, capture_latency=timedelta(milliseconds=40)
        )
        self.cogmatrix.finish.assert_called_once_with(
            self.session,
            camera_video="recorded",
            subject_configs=self.configs,
            steps=self.steps,
        )
        self.assertIn(
            RunEndStep.UPLOAD_RECORDING, self.mocks["RunEnd"].call_args.args[0]
        )

    def test_a_crash_still_uploads_the_camera_video(self) -> None:
        self.session.config.record_camera = True
        self.camera.stop.return_value = "recorded"
        self.game.play.side_effect = RuntimeError("boom")

        with self.assertRaises(RuntimeError):
            run.run_experiment(
                SceneManager(),
                argv=FROM_FILE,
                cogmatrix_session=COGMATRIX_SESSION,
            )

        self.cogmatrix.finish.assert_called_once_with(
            self.session,
            aborted=True,
            camera_video="recorded",
            steps=self.steps,
        )

    def test_sigterm_ends_the_game_loop(self) -> None:
        run.run_experiment(
            SceneManager(), argv=FROM_FILE, cogmatrix_session=COGMATRIX_SESSION
        )

        signum, handler = self.mocks["signal"].signal.call_args.args
        self.assertIs(signum, self.mocks["signal"].SIGTERM)
        handler(15, None)
        self.game.request_quit.assert_called_once_with()

    def test_help_lists_the_flags_and_starts_nothing(self) -> None:
        out = StringIO()
        with redirect_stdout(out):
            run.run_experiment(SceneManager(), argv=["--help"])

        self.assertIn("--config", out.getvalue())
        self.assertIn("--manifest", out.getvalue())
        self.mocks["run_rig_wizard"].assert_not_called()
        self.read.assert_not_called()

    def test_argv_defaults_to_the_command_line(self) -> None:
        with patch("sys.argv", ["main.py", "--config", "c.json"]):
            run.run_experiment(SceneManager())

        self.read.assert_called_once_with(Path("c.json"))
        self.mocks["run_rig_wizard"].assert_not_called()

    def test_an_unknown_flag_exits_without_a_run(self) -> None:
        with redirect_stderr(StringIO()), self.assertRaises(SystemExit) as raised:
            run.run_experiment(SceneManager(), argv=["--no-manifest"])

        self.assertEqual(raised.exception.code, 2)
        self.mocks["run_rig_wizard"].assert_not_called()


class CliTests(unittest.TestCase):
    @patch.object(cli, "setup_logging")
    @patch.object(cli, "set_base_path")
    @patch.object(cli, "run_experiment")
    def test_run_passes_its_arguments(
        self, run_experiment: Mock, _set_base_path: Mock, _setup_logging: Mock
    ) -> None:
        cli.main(["run", "--config", "c.json"])
        cli.main(["run", "--manifest"])
        cli.main(["--config", "c.json"])
        cli.main(["run"])
        cli.main([])

        self.assertEqual(
            [call.kwargs["argv"] for call in run_experiment.call_args_list],
            [["--config", "c.json"], ["--manifest"], ["--config", "c.json"], [], []],
        )

    @patch.object(cli, "run_experiment")
    def test_schema_prints_json_without_a_run(self, run_experiment: Mock) -> None:
        out = StringIO()
        with redirect_stdout(out):
            cli.main(["schema"])

        self.assertIn("properties", json.loads(out.getvalue()))
        run_experiment.assert_not_called()

    @patch.object(cli, "run_experiment")
    def test_help_lists_the_commands_and_flags(self, run_experiment: Mock) -> None:
        out = StringIO()
        with redirect_stdout(out):
            cli.main(["--help"])

        for name in ("run", "schema", "--config", "--manifest"):
            self.assertIn(name, out.getvalue())
        run_experiment.assert_not_called()


if __name__ == "__main__":
    unittest.main()
