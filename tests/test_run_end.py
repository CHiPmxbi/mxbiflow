import os
import time
import unittest
from collections.abc import Callable
from datetime import UTC, datetime, timedelta
from threading import Timer
from unittest.mock import Mock, patch

import pygame
from pygame import Event
from pymotego.errors import ProblemError
from test_session import make_session

from mxbiflow.cogsoma.report.run_end import (
    SUMMARY_BROADCAST,
    CogmoteStatus,
    CogmoteStatusError,
    RunEnd,
    RunEndStep,
)
from mxbiflow.infra.post_processing import run_summary
from mxbiflow.models.trial import TrialMark
from mxbiflow.ui.run_end_screen import RunEndScreen, draw


def mark(correct: bool | None) -> TrialMark:
    return TrialMark(
        at=datetime.now(UTC),
        animal="animal-1",
        stage="vocalization_discriminate",
        level=2,
        trial_id=1,
        correct=correct,
    )


class RunEndTests(unittest.TestCase):
    def test_reports_every_change_and_the_final_state(self) -> None:
        client = Mock()
        steps = RunEnd(
            [RunEndStep.UPLOAD_RECORDING, RunEndStep.SEND_REPORT], client=client
        )

        steps.start(RunEndStep.UPLOAD_RECORDING, done=0, total=10, unit=True)
        steps.done(RunEndStep.UPLOAD_RECORDING)
        steps.start(RunEndStep.SEND_REPORT)
        steps.fail([RunEndStep.SEND_REPORT], "offline", retry=False)
        steps.close()

        sent = [call.kwargs for call in client.patch_status.call_args_list]
        self.assertEqual([s["state"] for s in sent], ["finishing"] * 5 + ["failed"])
        self.assertEqual([s.get("pid") for s in sent], [os.getpid()] * 5 + [None])
        first = sent[0]["steps"]
        self.assertEqual([s.state for s in first], ["waiting", "waiting"])
        self.assertEqual(first[0].label, "Upload the camera recording")
        report = sent[-1]["steps"][1]
        self.assertEqual(
            (report.state, report.reason, report.retry), ("failed", "offline", False)
        )
        client.close.assert_called_once_with()

    def test_all_done_ends_idle(self) -> None:
        client = Mock()
        steps = RunEnd([RunEndStep.SEND_REPORT], client=client)
        steps.done(RunEndStep.SEND_REPORT, url="https://mote/r/1")
        steps.close()

        last = client.patch_status.call_args.kwargs
        self.assertEqual(last["state"], "idle")
        self.assertEqual(last["steps"][0].url, "https://mote/r/1")

    def test_byte_progress_is_throttled(self) -> None:
        client = Mock()
        steps = RunEnd([RunEndStep.UPLOAD_RECORDING], client=client, interval_s=60)
        steps.start(RunEndStep.UPLOAD_RECORDING, done=0, total=10, unit=True)
        for done in range(1, 10):
            steps.progress(RunEndStep.UPLOAD_RECORDING, done)

        self.assertEqual(client.patch_status.call_count, 2)
        self.assertEqual(steps.steps[0].done, 9)

    def test_an_absent_cogmotego_is_not_an_error(self) -> None:
        client = Mock()
        client.patch_status.side_effect = ConnectionError("refused")
        steps = RunEnd([RunEndStep.SEND_REPORT], client=client)
        steps.done(RunEndStep.SEND_REPORT)
        steps.close()

        self.assertEqual(steps.steps[0].state, "done")

    @patch("mxbiflow.cogsoma.report.run_end.Broadcast")
    @patch("mxbiflow.cogsoma.report.run_end.Client")
    def test_a_run_start_that_cogmotego_does_not_take_refuses_the_run(
        self, client: Mock, broadcast: Mock
    ) -> None:
        patch_status = client.return_value.__enter__.return_value.patch_status
        for error, reason in (
            (ConnectionError("refused"), "cannot report the run start"),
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
                CogmoteStatus().run_started(make_session())

        broadcast.assert_not_called()

    @patch("mxbiflow.cogsoma.report.run_end.Broadcast")
    @patch("mxbiflow.cogsoma.report.run_end.Client")
    def test_run_started_drops_the_last_steps_and_summary(
        self, client: Mock, broadcast: Mock
    ) -> None:
        session = make_session()
        session.state.start_at = datetime(2026, 10, 27, 9, tzinfo=UTC)

        CogmoteStatus().run_started(session)

        client.return_value.__enter__.return_value.patch_status.assert_called_once_with(
            state="running", pid=os.getpid(), started_at=session.start_at, steps=None
        )
        broadcast.return_value.__enter__.return_value.delete.assert_called_once_with(
            SUMMARY_BROADCAST
        )


class RunSummaryTests(unittest.TestCase):
    def test_summarizes_trials_accuracy_and_levels(self) -> None:
        session = make_session()
        start = datetime(2026, 10, 27, 9, tzinfo=UTC)
        session.state.start_at = start
        session.state.end_at = start + timedelta(minutes=30)
        session.animals["animal-1"].current_stage.level = 3

        summary = run_summary(
            session, [mark(True), mark(False), mark(True), mark(None)]
        )

        self.assertEqual(summary.duration_seconds, 1800)
        [animal] = summary.animals
        self.assertAlmostEqual(animal.accuracy or 0, 2 / 3)
        [stage] = animal.stages
        self.assertEqual((stage.initial_level, stage.final_level), (2, 3))
        self.assertIsNone(run_summary(session, []).animals[0].accuracy)


class RunEndScreenTests(unittest.TestCase):
    def setUp(self) -> None:
        os.environ.setdefault("SDL_VIDEODRIVER", "dummy")

    def test_draws_the_summary_and_every_step_state(self) -> None:
        steps = RunEnd(
            [RunEndStep.UPLOAD_RECORDING, RunEndStep.SEND_REPORT], client=Mock()
        )
        steps.start(RunEndStep.UPLOAD_RECORDING, done=5e6, total=2e7, unit=True)
        steps.fail([RunEndStep.SEND_REPORT], "offline", retry=False)
        pygame.display.init()
        pygame.font.init()
        try:
            summary = run_summary(make_session(), [])
            for size in ((1024, 600), (800, 480), (320, 240)):
                screen = pygame.display.set_mode(size)
                draw(screen, summary, steps.steps, finished=False)
                draw(screen, summary, steps.steps, finished=True, closing_s=7)
                draw(screen, summary, (), finished=True, closing_s=0)
                draw(screen, summary, (), finished=True, closing_s=3, buttons=True)
                draw(screen, summary, (), finished=True, buttons=True)
        finally:
            pygame.display.quit()

    def open(self) -> RunEndScreen:
        screen = RunEndScreen(
            run_summary(make_session(), []), size=(1024, 600), fullscreen=False
        )
        self.addCleanup(screen.close)
        return screen

    def click(self, x: int, y: int, *, after_s: float = 0.2) -> None:
        event = Event(pygame.MOUSEBUTTONDOWN, pos=(x, y), button=1)
        timer = Timer(after_s, pygame.event.post, [event])
        timer.start()
        self.addCleanup(timer.join)

    def seconds(self, show: Callable[[], None]) -> float:
        started = time.monotonic()
        show()
        return time.monotonic() - started

    def test_runs_the_work_and_stays_open_for_the_next(self) -> None:
        screen, work = self.open(), Mock()

        screen.run(work)
        screen.run(work)
        screen.count_down(0)

        self.assertEqual(work.call_count, 2)

    def test_close_ends_the_countdown(self) -> None:
        screen = self.open()
        self.click(930, 560)

        self.assertLess(self.seconds(lambda: screen.count_down(5, buttons=True)), 2)

    def test_a_stopped_countdown_stays_until_closed(self) -> None:
        screen = self.open()
        self.click(750, 560)
        self.click(750, 560, after_s=0.8)  # the button is gone
        self.click(930, 560, after_s=1.2)

        elapsed = self.seconds(lambda: screen.count_down(0.5, buttons=True))

        self.assertGreater(elapsed, 1.1)

    def test_without_buttons_a_touch_does_nothing(self) -> None:
        screen = self.open()
        self.click(930, 560)
        self.click(750, 560)

        elapsed = self.seconds(lambda: screen.count_down(0.6))

        self.assertGreater(elapsed, 0.5)
        self.assertLess(elapsed, 2)

    def test_a_click_from_before_the_countdown_does_not_count(self) -> None:
        screen = self.open()
        pygame.event.post(Event(pygame.MOUSEBUTTONDOWN, pos=(930, 560), button=1))

        elapsed = self.seconds(lambda: screen.count_down(0.5, buttons=True))

        self.assertGreater(elapsed, 0.4)


if __name__ == "__main__":
    unittest.main()
