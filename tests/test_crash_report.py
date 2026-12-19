import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from types import SimpleNamespace
from unittest.mock import Mock, patch

from loguru import logger as loguru_logger
from pymotego import MAX_NOTIFICATION_BODY_BYTES
from sessions import session_of

from mxbiflow.cogsoma.cogmote.crash_report import (
    CrashReports,
    build_crash_report,
    send_crash_report,
)
from mxbiflow.core.path import set_base_path
from mxbiflow.models.session import Session
from mxbiflow.models.session_config import SessionConfig


def _make_session() -> Session:
    return session_of(SessionConfig())


class BuildCrashReportTests(unittest.TestCase):
    def test_contains_exception_info_and_traceback(self) -> None:
        try:
            raise ValueError("boom")
        except ValueError as exc:
            report = build_crash_report(
                exc, _make_session(), Path("/nonexistent/mxbi.log"), device_name="mxbi5"
            )

        self.assertEqual(report.title, "mxbi5 Crash Report")
        self.assertIn("Crash Report - mxbi5", report.body)
        self.assertIn("Crash time:", report.body)
        self.assertIn("ValueError: boom", report.body)
        self.assertIn("test_contains_exception_info_and_traceback", report.body)
        self.assertIn("no animals configured", report.body)
        self.assertIn("the session did not start", report.body)
        self.assertIn("Python:", report.body)
        self.assertIn("mxbiflow:", report.body)

    def test_appends_log_tail_when_present(self) -> None:
        with TemporaryDirectory() as tmp:
            set_base_path(Path(tmp))
            log_file = Path(tmp) / "log" / "mxbi.log"
            log_file.parent.mkdir()
            log_file.write_text("session log line", encoding="utf-8")

            report = build_crash_report(
                ValueError("x"), _make_session(), log_file, device_name="mxbi5"
            )

            self.assertTrue(
                report.body.endswith("Log tail (mxbi.log):\nsession log line")
            )

    def test_log_tail_keeps_whole_last_lines_within_limit(self) -> None:
        with TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "mxbi.log"
            lines = [f"line {i:05d}" for i in range(5000)]
            log_file.write_text("\n".join(lines), encoding="utf-8")

            report = build_crash_report(
                ValueError("x"), _make_session(), log_file, device_name="mxbi5"
            )

            self.assertLessEqual(len(report.body.encode()), MAX_NOTIFICATION_BODY_BYTES)
            tail = report.body.split("Log tail (mxbi.log):\n")[1]
            self.assertTrue(tail.startswith("line "))
            self.assertTrue(tail.endswith("line 04999"))

    def test_log_tail_shows_json_entries_without_variable_values(self) -> None:
        with TemporaryDirectory() as tmp:
            log_file = Path(tmp) / "mxbi.log"
            sink = loguru_logger.add(log_file, serialize=True, diagnose=True)
            password = "hunter" + str(2)
            try:
                int(password)
            except ValueError:
                loguru_logger.exception("cannot read the number")
            loguru_logger.remove(sink)
            self.assertIn("hunter2", log_file.read_text(encoding="utf-8"))

            report = build_crash_report(
                RuntimeError("x"), _make_session(), log_file, device_name="mxbi5"
            )

        tail = report.body.split("Log tail (mxbi.log):\n")[1]
        self.assertRegex(
            tail,
            r"^\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3} ERROR cannot read the number$",
        )

    def test_missing_log_file_is_skipped(self) -> None:
        report = build_crash_report(
            ValueError("x"),
            _make_session(),
            Path("/nonexistent/mxbi.log"),
            device_name="mxbi5",
        )

        self.assertNotIn("Log tail", report.body)


class SendCrashReportTests(unittest.TestCase):
    @patch("mxbiflow.cogsoma.cogmote.crash_report.get_default_log_file_path")
    @patch("mxbiflow.cogsoma.cogmote.crash_report.notify")
    @patch("mxbiflow.cogsoma.cogmote.crash_report.build_crash_report")
    def test_sends_the_report_with_the_runs_log(
        self,
        build_report: Mock,
        notify: Mock,
        get_default_log_file_path: Mock,
    ) -> None:
        report = SimpleNamespace(title="mxbi5 Crash Report", body="boom")
        build_report.return_value = report
        get_default_log_file_path.return_value = Path("log/mxbi.log")
        error = RuntimeError("boom")
        session = _make_session()

        send_crash_report(error, session, device_name="mxbi5")

        build_report.assert_called_once_with(
            error, session, Path("log/mxbi.log"), device_name="mxbi5"
        )
        notify.assert_called_once_with(report.title, report.body, severity="critical")

    @patch("mxbiflow.cogsoma.cogmote.crash_report.notify", side_effect=RuntimeError)
    @patch(
        "mxbiflow.cogsoma.cogmote.crash_report.build_crash_report", return_value=Mock()
    )
    def test_send_failure_is_suppressed(
        self,
        _build_report: Mock,
        _notify: Mock,
    ) -> None:
        send_crash_report(ValueError("original"), _make_session(), device_name="mxbi5")


class CrashReportsTests(unittest.TestCase):
    def run_block(self, error: BaseException | None) -> Mock:
        game = Mock(session=_make_session())
        with patch("mxbiflow.cogsoma.cogmote.crash_report.notify") as notify:
            CrashReports(game).__exit__(
                None if error is None else type(error), error, None
            )
        return notify

    def test_a_local_run_that_crashes_calls_a_person(self) -> None:
        notify = self.run_block(RuntimeError("boom"))

        [title, body] = notify.call_args.args
        self.assertIn("Crash Report", title)
        self.assertIn("RuntimeError: boom", body)

    def test_a_run_a_person_ends_is_no_crash(self) -> None:
        self.run_block(None).assert_not_called()
        self.run_block(KeyboardInterrupt()).assert_not_called()


if __name__ == "__main__":
    unittest.main()
