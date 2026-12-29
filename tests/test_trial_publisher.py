import json
import os
import unittest
from datetime import UTC, datetime
from unittest.mock import Mock, patch

from httpx import Response
from pydantic import BaseModel, Field
from pymotego.errors import ProblemError
from test_session import make_session

from mxbiflow.cogsoma.cogmote.trial_publisher import (
    BROADCAST_NAME,
    HINT_BROADCAST_NAME,
    TrialPublisher,
    clear_trials,
)
from mxbiflow.models import COLUMN, AnimalBaseInfo
from mxbiflow.models.trial import TrialMark


class Stimulus(BaseModel):
    frequency_hz: int = Field(title="Frequency", json_schema_extra={"unit": "Hz"})


class Result(BaseModel):
    animal: AnimalBaseInfo
    stimulus: Stimulus
    response_latency_ms: float | None = Field(
        None, title="Reaction time", json_schema_extra={"unit": "ms", **COLUMN}
    )


def make_result(level: int = 2) -> Result:
    return Result(
        animal=AnimalBaseInfo(
            animal="animal-1",
            trial_id=7,
            level=level,
            level_trial_id=3,
            animal_session_id=1,
            animal_session_trial_id=4,
        ),
        stimulus=Stimulus(frequency_hz=440),
        response_latency_ms=512.5,
    )


def marks(*results: bool | None) -> list[TrialMark]:
    """The trials of animal-1 so far, with these results."""
    return [
        TrialMark(
            at=datetime(2026, 10, 26, 9, tzinfo=UTC),
            animal="animal-1",
            stage="vocalization_discriminate",
            level=2,
            trial_id=number,
            correct=correct,
        )
        for number, correct in enumerate(results, start=1)
    ]


def published(broadcast: Mock, name: str) -> list[object]:
    return [
        json.loads(call.args[1])
        for call in broadcast.publish.call_args_list
        if call.args[0] == name
    ]


def make_publisher() -> tuple[TrialPublisher, Mock, Mock]:
    session = make_session()
    session.set_current_animal("animal-1")
    session.state.start_at = datetime(2026, 10, 26, 9, tzinfo=UTC)
    device_status = Mock()
    broadcast = Mock()
    return (
        TrialPublisher(session, device_status=device_status, broadcast=broadcast),
        device_status,
        broadcast,
    )


class TrialPublisherTests(unittest.TestCase):
    def test_patches_status_and_broadcasts_each_trial(self) -> None:
        publisher, device_status, broadcast = make_publisher()

        publisher.publish({"result": "correct"}, correct=True)
        self.assertEqual(len(published(broadcast, BROADCAST_NAME)), 1)
        publisher.publish({"result": "incorrect"}, correct=False)
        publisher.publish(
            {"result": "aborted"},
            correct=None,
        )
        publisher.close()

        patches = [call.kwargs for call in device_status.patch.call_args_list]
        self.assertEqual(
            patches[0],
            {
                "timeout": 100,
                "state": "running",
                "pid": os.getpid(),
                "subject": "animal-1",
                "task": "vocalization_discriminate@2",
                "started_at": datetime(2026, 10, 26, 9, tzinfo=UTC),
            },
        )
        self.assertEqual(
            patches[3],
            {"timeout": 100, "subject": None, "task": None, "started_at": None},
        )

        event = published(broadcast, BROADCAST_NAME)[0]
        assert isinstance(event, dict)
        self.assertEqual(event["animal"], "animal-1")
        self.assertEqual(event["stage"], "vocalization_discriminate")
        self.assertEqual(event["level"], 2)
        self.assertIs(event["correct"], True)
        self.assertEqual(event["record"], {"result": "correct"})
        device_status.close.assert_called_once_with()
        self.assertEqual(broadcast.remove.call_count, 2)
        broadcast.close.assert_called_once_with()

    def test_published_json_round_trips_through_latest_and_sse(self) -> None:
        import httpx
        from pymotego import Broadcast

        from mxbiflow.cogsoma.cogmote.device_status import (
            SUMMARY_BROADCAST,
            CogmoteStatus,
        )
        from mxbiflow.infra.post_processing import summarize

        publisher, _, broadcast = make_publisher()
        publisher.publish(make_result(), correct=True)
        publisher.close()
        session = make_session()
        session.state.start_at = datetime(2026, 10, 26, 9, tzinfo=UTC)
        session.state.end_at = datetime(2026, 10, 26, 10, tzinfo=UTC)
        with patch("mxbiflow.cogsoma.cogmote.device_status.Broadcast") as factory:
            factory.return_value.__enter__.return_value = broadcast
            CogmoteStatus().publish_summary(summarize(session, marks(True)))
        self.assertEqual(
            [c.args[0] for c in broadcast.publish.call_args_list],
            [HINT_BROADCAST_NAME, BROADCAST_NAME, SUMMARY_BROADCAST],
        )
        uid = "00000000-0000-4000-8000-000000000001"
        event = ""

        def respond(request: httpx.Request) -> httpx.Response:
            nonlocal event
            if request.method == "POST":
                event = json.dumps(
                    {
                        "broadcast_id": uid,
                        "seq": 1,
                        "received_at": "2026-10-26T10:00:00Z",
                        "data": json.loads(request.content),
                    }
                )
                return httpx.Response(201, text=event)
            if request.url.path.endswith("/latest"):
                return httpx.Response(200, text=event)
            return httpx.Response(
                200,
                headers={"Content-Type": "text/event-stream"},
                text=f"id: {uid}:1\ndata: {event}\n\n",
            )

        with Broadcast(transport=httpx.MockTransport(respond)) as api:
            for call in broadcast.publish.call_args_list:
                channel, payload = call.args
                self.assertIsInstance(payload, str)
                sent = api.publish(channel, payload)
                assert sent is not None
                with api.subscribe(channel) as stream:
                    for result in (sent, api.latest(channel), next(stream)):
                        self.assertEqual(json.loads(result.data), json.loads(payload))
                        self.assertIsInstance(json.loads(result.data), dict)

    def test_a_second_close_does_nothing(self) -> None:
        publisher, device_status, broadcast = make_publisher()

        publisher.close()
        publisher.close()

        broadcast.publish.assert_not_called()
        device_status.patch.assert_called_once()
        device_status.close.assert_called_once_with()
        self.assertEqual(broadcast.remove.call_count, 2)
        broadcast.close.assert_called_once_with()

    def test_record_is_made_json_compatible(self) -> None:
        publisher, _, broadcast = make_publisher()
        at = datetime(2026, 10, 26, tzinfo=UTC)

        publisher.publish({"at": at}, correct=True)
        publisher.close()

        _, event = broadcast.publish.call_args.args
        self.assertEqual(json.loads(event)["record"], {"at": str(at)})

    def test_record_model_context_is_not_repeated(self) -> None:
        publisher, _, broadcast = make_publisher()

        # Settlement leveled the animal up before the trial was published.
        publisher.publish(make_result(level=1), correct=True)
        publisher.close()

        event = published(broadcast, BROADCAST_NAME)[0]
        self.assertEqual(
            event,
            {
                "trial_id": 7,
                "animal": "animal-1",
                "stage": "vocalization_discriminate",
                "level": 1,
                "correct": True,
                "level_trial_id": 3,
                "animal_session_id": 1,
                "animal_session_trial_id": 4,
                "session_id": 0,
                "record": {
                    "stimulus": {"frequency_hz": 440},
                    "response_latency_ms": 512.5,
                },
            },
        )

    def test_publishes_the_hint_when_the_record_model_changes(self) -> None:
        publisher, _, broadcast = make_publisher()

        publisher.publish(make_result(), correct=True)
        publisher.publish(make_result(), correct=False)
        publisher.publish({"result": "legacy"}, correct=None)
        publisher.close()

        names = [call.args[0] for call in broadcast.publish.call_args_list]
        self.assertEqual(
            names,
            [
                HINT_BROADCAST_NAME,
                BROADCAST_NAME,
                BROADCAST_NAME,
                HINT_BROADCAST_NAME,
                BROADCAST_NAME,
            ],
        )
        hint = published(broadcast, HINT_BROADCAST_NAME)[0]
        assert isinstance(hint, dict)
        self.assertIn("record.response_latency_ms", hint["columns"])

    def test_failures_do_not_stop_publishing(self) -> None:
        publisher, device_status, broadcast = make_publisher()
        broadcast.publish.side_effect = [Mock(), ConnectionError("down"), Mock()]

        with self.assertLogs("mxbiflow", level="INFO") as logs:
            publisher.publish({}, correct=True)
            publisher.publish({}, correct=True)
            publisher.close()

        self.assertEqual(len(published(broadcast, BROADCAST_NAME)), 2)
        self.assertEqual(device_status.patch.call_count, 3)
        self.assertIn("failed to publish trial status", logs.output[0])
        self.assertIn("recovered", logs.output[1])


if __name__ == "__main__":
    unittest.main()


def problem(status: int) -> ProblemError:
    return ProblemError(
        Response(status), type="about:blank", title="error", detail=None, code=None
    )


class ClearTrialsTests(unittest.TestCase):
    def test_deletes_the_trials_broadcast(self) -> None:
        broadcast = Mock()

        clear_trials(broadcast)

        self.assertEqual(
            [call.args for call in broadcast.remove.call_args_list],
            [(BROADCAST_NAME,), (HINT_BROADCAST_NAME,)],
        )

    def test_failure_to_clear_is_ignored(self) -> None:
        for error in (problem(500), ConnectionError("refused")):
            with self.subTest(error=error):
                clear_trials(Mock(remove=Mock(side_effect=error)))

    def test_closes_the_broadcast_it_creates(self) -> None:
        with patch("mxbiflow.cogsoma.cogmote.trial_publisher.Broadcast") as broadcast:
            clear_trials()

        self.assertEqual(broadcast.return_value.remove.call_count, 2)
        broadcast.return_value.close.assert_called_once_with()
