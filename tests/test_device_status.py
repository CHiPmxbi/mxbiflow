import os
import time
import unittest
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from threading import Timer
from typing import Any
from unittest.mock import Mock, patch

import pygame
from pygame import Event
from pymotego.errors import ProblemError
from test_session import make_session

from mxbiflow.cogsoma.cogmote.device_status import (
    SUMMARY_BROADCAST,
    CogmoteStatus,
    CogmoteStatusError,
    StatusReporter,
)
from mxbiflow.infra.post_processing import summarize
from mxbiflow.infra.progress import Progress, Step
from mxbiflow.models.trial import TrialMark
from mxbiflow.ui.run_end_window import RunEndWindow
from mxbiflow.ui.run_end_window.canvas import Canvas
from mxbiflow.ui.run_end_window.view import Countdown, WindowContent, draw

UPLOAD = Step("upload", "Upload the recording")
REPORT = Step("report", "Send the report")


def mark(correct: bool | None) -> TrialMark:
    return TrialMark(
        at=datetime.now(UTC),
        animal="animal-1",
        stage="vocalization_discriminate",
        level=2,
        trial_id=1,
        correct=correct,
    )


class ProgressTests(unittest.TestCase):
    def test_a_failure_spares_what_is_done_or_not_listed(self) -> None:
        progress = Progress()
        progress.add([UPLOAD])
        progress.start(UPLOAD)
        progress.done(UPLOAD)

        progress.fail([UPLOAD, REPORT], "offline")

        self.assertEqual([s.state for s in progress.steps], ["done"])

    def test_a_started_step_need_not_be_added(self) -> None:
        progress = Progress()

        progress.start(UPLOAD, total=3)

        self.assertEqual(progress.steps[0].total, 3)

    def test_an_unknown_step_is_an_error(self) -> None:
        with self.assertRaisesRegex(ValueError, "upload was not started"):
            Progress().done(UPLOAD)


class StepBlockTests(unittest.TestCase):
    def setUp(self) -> None:
        self.progress = Progress()
        self.seen: list[list[str]] = []
        self.progress.on_change(lambda: self.seen.append(self.states()))

    def states(self) -> list[str]:
        return [now.state for now in self.progress.steps]

    def test_the_steps_are_shown_while_the_block_does_them(self) -> None:
        with self.progress.step(UPLOAD, REPORT):
            self.assertEqual(self.states(), ["running", "waiting"])
            self.progress.done(UPLOAD, url="https://mote/r/1")

        self.assertEqual(self.states(), ["done", "done"])
        self.assertEqual(self.progress.steps[0].url, "https://mote/r/1")
        self.assertEqual(self.seen[-1], ["done", "done"])

    def test_an_error_fails_what_is_left_and_the_program_goes_on(self) -> None:
        with self.progress.step(UPLOAD, REPORT):
            self.progress.done(UPLOAD)
            raise ConnectionError("offline")

        self.assertEqual(self.states(), ["done", "failed"])
        self.assertEqual(self.progress.steps[1].reason, "offline")

    def test_ctrl_c_is_not_a_failed_step(self) -> None:
        with self.assertRaises(KeyboardInterrupt), self.progress.step(UPLOAD):
            raise KeyboardInterrupt


class StatusReporterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.device_status = Mock()
        self.progress = Progress()
        self.reporter = StatusReporter(
            self.progress, device_status=self.device_status, interval_s=60
        )

    def sent(self) -> list[dict[str, Any]]:
        return [call.kwargs for call in self.device_status.patch.call_args_list]

    def test_reports_every_change_and_the_final_state(self) -> None:
        self.progress.add([UPLOAD, REPORT])
        self.progress.start(UPLOAD, total=10, in_bytes=True)
        self.progress.done(UPLOAD)
        self.progress.start(REPORT)
        self.progress.fail([REPORT], "offline")
        self.reporter.close()

        sent = self.sent()
        self.assertEqual([s["state"] for s in sent], ["finishing"] * 6 + ["idle"])
        self.assertEqual([s.get("pid") for s in sent], [os.getpid()] * 6 + [None])
        self.assertEqual(
            [s.model_dump(exclude_none=True) for s in sent[2]["steps"]],
            [
                {
                    "name": "upload",
                    "state": "running",
                    "label": "Upload the recording",
                    "done": 0,
                    "total": 10,
                    "unit": "bytes",
                },
                {"name": "report", "state": "waiting", "label": "Send the report"},
            ],
        )
        report = sent[-1]["steps"][1]
        self.assertEqual((report.state, report.reason), ("failed", "offline"))
        self.device_status.close.assert_called_once_with()

    def test_run_failure_still_marks_the_device_failed(self) -> None:
        run = Step("run", "Experiment")
        self.progress.start(run)
        self.progress.fail([run], "failed")
        self.reporter.close()
        self.assertEqual(self.sent()[-1]["state"], "failed")

    def test_all_done_ends_idle(self) -> None:
        self.progress.start(REPORT)
        self.progress.done(REPORT, url="https://mote/r/1")
        self.reporter.close()

        last = self.sent()[-1]
        self.assertEqual(last["state"], "idle")
        self.assertEqual(last["steps"][0].url, "https://mote/r/1")

    def test_progress_within_a_step_is_throttled(self) -> None:
        self.progress.start(UPLOAD, total=10, in_bytes=True)
        for done in range(1, 10):
            self.progress.advance(UPLOAD, done)

        self.assertEqual(len(self.sent()), 2)  # opened, started

        self.progress.done(UPLOAD)

        self.assertEqual(self.sent()[-1]["steps"][0].done, 9)

    def test_an_absent_cogmotego_is_not_an_error(self) -> None:
        self.device_status.patch.side_effect = ConnectionError("refused")

        self.progress.start(REPORT)
        self.progress.done(REPORT)
        self.reporter.close()

        self.assertEqual(self.progress.steps[0].state, "done")


class CogmoteStatusTests(unittest.TestCase):
    @patch("mxbiflow.cogsoma.cogmote.device_status.DeviceStatus")
    def test_a_run_start_that_cogmotego_does_not_take_refuses_the_run(
        self, device_status: Mock
    ) -> None:
        patch_status = device_status.return_value.__enter__.return_value.patch
        patch_status.side_effect = ConnectionError("refused")
        CogmoteStatus().show_running(make_session())
        for error, reason in (
            (
                ProblemError(
                    Mock(status_code=400),
                    type="about:blank",
                    title="Bad Request",
                    detail="pid is required",
                    code=None,
                ),
                "cogmoteGO refused the run start: 400 Bad Request: pid is required",
            ),
        ):
            patch_status.side_effect = error
            with self.assertRaisesRegex(CogmoteStatusError, reason):
                CogmoteStatus().show_running(make_session())

    @patch("mxbiflow.cogsoma.cogmote.device_status.DeviceStatus")
    def test_shows_the_device_running_without_the_last_steps(
        self, device_status: Mock
    ) -> None:
        session = make_session()
        session.state.start_at = datetime(2026, 10, 27, 9, tzinfo=UTC)

        CogmoteStatus().show_running(session)

        device_status.return_value.__enter__.return_value.patch.assert_called_once_with(
            timeout=100,
            state="running",
            pid=os.getpid(),
            session_id=str(session.session_id),
            started_at=session.start_at,
            steps=None,
        )

    @patch("mxbiflow.cogsoma.cogmote.device_status.Broadcast")
    def test_clears_the_last_summary(self, broadcast: Mock) -> None:
        CogmoteStatus().clear_summary()

        broadcast.return_value.__enter__.return_value.remove.assert_called_once_with(
            SUMMARY_BROADCAST
        )


class RunSummaryTests(unittest.TestCase):
    def test_summarizes_trials_accuracy_and_levels(self) -> None:
        session = make_session()
        start = datetime(2026, 10, 27, 9, tzinfo=UTC)
        session.state.start_at = start
        session.state.end_at = start + timedelta(minutes=30)
        stage = session.animals["animal-1"].current_stage
        stage.require_levels().level_up(last_level=3)

        summary = summarize(session, [mark(True), mark(False), mark(True), mark(None)])

        self.assertEqual(summary.duration_seconds, 1800)
        [animal] = summary.animals
        self.assertAlmostEqual(animal.accuracy or 0, 2 / 3)
        [stage] = animal.stages
        self.assertEqual((stage.initial_level, stage.final_level), (2, 3))
        self.assertIsNone(summarize(session, []).animals[0].accuracy)


class RunEndScreenTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

    def test_draws_the_summary_and_every_step_state(self) -> None:
        steps = Progress()
        steps.add([UPLOAD, REPORT])
        steps.start(UPLOAD, total=2e7, in_bytes=True)
        steps.advance(UPLOAD, 5e6)
        steps.fail([REPORT], "offline")
        pygame.display.init()
        pygame.font.init()
        try:
            summary = summarize(make_session(), [])
            for size in ((1024, 600), (800, 480), (320, 240)):
                canvas = Canvas(pygame.display.set_mode(size))
                stopped = Countdown(3)
                stopped.stop()
                for countdown, buttons in (
                    (None, False),
                    (Countdown(7), False),
                    (Countdown(3), True),
                    (stopped, True),
                ):
                    for shown in (steps.steps, ()):
                        draw(
                            canvas,
                            WindowContent(summary, shown, countdown, buttons=buttons),
                        )
        finally:
            pygame.display.quit()

    def open(self) -> RunEndWindow:
        window = RunEndWindow(
            summarize(make_session(), []),
            Progress(),
            size=(1024, 600),
            fullscreen=False,
        )
        self.addCleanup(window.close)
        return window

    def click(self, x: int, y: int, *, after_s: float = 0.2) -> None:
        event = Event(pygame.MOUSEBUTTONDOWN, pos=(x, y), button=1)
        timer = Timer(after_s, pygame.event.post, [event])
        timer.start()
        self.addCleanup(timer.join)

    def seconds(self, show: Callable[[], None]) -> float:
        started = time.monotonic()
        show()
        return time.monotonic() - started

    def listen(self, progress: Progress) -> RunEndWindow:
        window = RunEndWindow(
            summarize(make_session(), []),
            progress,
            size=(1024, 600),
            fullscreen=False,
        )
        self.addCleanup(window.close)
        progress.on_change(window.show)
        return window

    @patch("mxbiflow.ui.run_end_window.window.draw")
    def test_is_drawn_when_a_step_changes_but_not_for_every_byte(
        self, draw: Mock
    ) -> None:
        progress = Progress()
        self.listen(progress)

        with (
            patch("mxbiflow.ui.run_end_window.window._REDRAW_S", 60),
            progress.step(UPLOAD),
        ):
            for done in range(1000):
                progress.advance(UPLOAD, done)

        drawn = [
            [now.state for now in call.args[1].steps] for call in draw.call_args_list
        ]
        self.assertEqual(drawn, [["waiting"], ["running"], ["done"]])

    @patch(
        "mxbiflow.ui.run_end_window.window.draw", side_effect=pygame.error("no display")
    )
    def test_a_broken_window_does_not_fail_the_step(self, draw: Mock) -> None:
        progress = Progress()
        window = self.listen(progress)

        with progress.step(UPLOAD):
            pass
        window.count_down()

        self.assertEqual(progress.steps[0].state, "done")
        draw.assert_called_once()  # it closed

    def test_close_ends_the_countdown(self) -> None:
        window = self.open()
        self.click(930, 560)

        self.assertLess(self.seconds(lambda: window.count_down(5, buttons=True)), 2)

    def test_a_stopped_countdown_stays_until_closed(self) -> None:
        window = self.open()
        self.click(750, 560)
        self.click(750, 560, after_s=0.8)  # the button is gone
        self.click(930, 560, after_s=1.2)

        elapsed = self.seconds(lambda: window.count_down(0.5, buttons=True))

        self.assertGreater(elapsed, 1.1)

    def test_without_buttons_a_touch_does_nothing(self) -> None:
        window = self.open()
        self.click(930, 560)
        self.click(750, 560)

        elapsed = self.seconds(lambda: window.count_down(0.6))

        self.assertGreater(elapsed, 0.5)
        self.assertLess(elapsed, 2)

    def test_a_click_from_before_the_countdown_does_not_count(self) -> None:
        window = self.open()
        pygame.event.post(Event(pygame.MOUSEBUTTONDOWN, pos=(930, 560), button=1))

        elapsed = self.seconds(lambda: window.count_down(0.5, buttons=True))

        self.assertGreater(elapsed, 0.4)


if __name__ == "__main__":
    unittest.main()
