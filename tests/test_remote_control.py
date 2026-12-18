import unittest
from collections.abc import Sequence
from datetime import UTC, datetime, timedelta
from unittest.mock import Mock, call

from pydantic import BaseModel, Field, JsonValue
from pymotego import Command, CommandDescription

from mxbiflow.cogsoma.cogmote.remote_control import RemoteControl, describe
from mxbiflow.commands import CommandRegistry, Reply
from mxbiflow.gameloop.builtin_commands import builtin_commands
from mxbiflow.gameloop.controls import Controls

ACTIONS = (
    "level_up",
    "level_down",
    "next_stage",
    "prev_stage",
    "switch_stage",
    "reward",
    "screenshot",
    "quit",
)


class FakeProxy:
    def __init__(self) -> None:
        self.commands: list[Command] = []
        self.replies: list[tuple[str, bool, str | None, JsonValue]] = []
        self.descriptions: Sequence[CommandDescription] = ()
        self.closed = False

    def push(self, command: str, **params: JsonValue) -> None:
        self.commands.append(
            Command(
                id=str(len(self.commands)),
                command=command,
                params=params,
                expires_at=datetime.now(UTC) + timedelta(seconds=5),
            )
        )

    def get_command(self, timeout: float = 0) -> Command | None:
        return self.commands.pop(0) if self.commands else None

    def reply(
        self,
        command: Command,
        ok: bool,
        message: str | None = None,
        data: JsonValue = None,
    ) -> None:
        self.replies.append((command.command, ok, message, data))

    def close(self) -> None:
        self.closed = True


class Hint(BaseModel):
    side: str = Field(pattern="^(left|right)$")


class RegistryTests(unittest.TestCase):
    def setUp(self) -> None:
        self.registry = CommandRegistry()
        self.hints: list[str] = []

        @self.registry.command(
            "show_hint", title="Show hint", params=Hint, confirm=True
        )
        def show_hint(params: Hint) -> Reply:
            self.hints.append(params.side)
            return Reply(message=f"hint on the {params.side}", data={"n": 1})

        @self.registry.command("noop", title="No-op")
        def noop(_params: object) -> None:
            pass

    def test_describes_commands(self) -> None:
        descriptions = [
            d.model_dump(mode="json", exclude_none=True)
            for d in map(describe, self.registry.commands)
        ]
        self.assertEqual(
            descriptions,
            [
                {
                    "name": "show_hint",
                    "title": "Show hint",
                    "params": Hint.model_json_schema(),
                    "confirm": True,
                    "stop": False,
                },
                {"name": "noop", "title": "No-op", "confirm": False, "stop": False},
            ],
        )

    def test_dispatches_validated_params(self) -> None:
        reply = self.registry.dispatch("show_hint", {"side": "left"})
        self.assertEqual(reply, Reply(message="hint on the left", data={"n": 1}))
        self.assertEqual(self.hints, ["left"])
        self.assertEqual(self.registry.dispatch("noop", {}), Reply())

    def test_rejects_invalid_commands(self) -> None:
        for command, params in [
            ("explode", {}),
            ("show_hint", {}),
            ("show_hint", {"side": "up"}),
            ("noop", {"x": 1}),
        ]:
            reply = self.registry.dispatch(command, params)
            self.assertFalse(reply.ok, (command, params))
            self.assertTrue(reply.message)
        self.assertEqual(
            self.registry.dispatch("explode", {}).message, "unknown command"
        )
        self.assertIn("side", self.registry.dispatch("show_hint", {}).message or "")
        self.assertEqual(self.hints, [])

    def test_duplicate_names_are_rejected(self) -> None:
        with self.assertRaises(ValueError):
            self.registry.command("noop", title="Again")(lambda _params: None)

    def test_failing_handler_replies_not_ok(self) -> None:
        @self.registry.command("broken", title="Broken")
        def broken(_params: object) -> None:
            raise RuntimeError("boom")

        self.assertEqual(
            self.registry.dispatch("broken", {}), Reply(ok=False, message="boom")
        )


class RemoteControlTests(unittest.TestCase):
    def setUp(self) -> None:
        self.controls = Mock(spec=Controls)
        for name in ACTIONS:
            getattr(self.controls, name).return_value = Reply()
        self.proxy = FakeProxy()
        self.opened = 0

    def _open_proxy(self, descriptions: Sequence[CommandDescription]) -> FakeProxy:
        self.opened += 1
        self.proxy.descriptions = descriptions
        return self.proxy

    def _registry(self) -> CommandRegistry:
        return CommandRegistry(builtin_commands(self.controls, ["detect", "train"]))

    def _remote(self) -> RemoteControl:
        return RemoteControl(
            self._registry(),
            open_proxy=self._open_proxy,  # type: ignore[arg-type]
        )

    def test_describes_builtin_commands(self) -> None:
        self._remote().poll()
        by_name = {d.name: d for d in self.proxy.descriptions}
        self.assertEqual(
            list(by_name),
            [
                "level_up",
                "level_down",
                "next_stage",
                "prev_stage",
                "switch_stage",
                "reward",
                "screenshot",
                "quit",
            ],
        )
        self.assertIsNone(by_name["screenshot"].params)
        self.assertTrue(by_name["quit"].confirm)
        self.assertEqual([c.name for c in by_name.values() if c.stop], ["quit"])
        stage = (by_name["switch_stage"].params or {})["properties"]
        self.assertEqual(stage["stage"]["enum"], ["detect", "train"])  # type: ignore[index]
        self.assertEqual((by_name["reward"].params or {})["required"], ["duration_ms"])

    def test_dispatches_every_command(self) -> None:
        for name in ["level_up", "level_down", "next_stage", "prev_stage"]:
            self.proxy.push(name)
        self.proxy.push("switch_stage", stage="detect")
        self.proxy.push("reward", duration_ms=300)
        self.proxy.push("screenshot")
        self.proxy.push("quit")
        self.controls.reward.return_value = Reply(message="gave it")
        remote = self._remote()

        remote.poll()

        self.assertEqual(
            self.controls.mock_calls,
            [
                call.level_up(),
                call.level_down(),
                call.next_stage(),
                call.prev_stage(),
                call.switch_stage("detect"),
                call.reward(300),
                call.screenshot(),
                call.quit(),
            ],
        )
        self.assertTrue(all(ok for _, ok, _, _ in self.proxy.replies))
        self.assertIn(("reward", True, "gave it", None), self.proxy.replies)

    def test_an_action_that_is_not_done_says_why(self) -> None:
        self.controls.level_up.return_value = Reply(ok=False, message="no animal")
        self.proxy.push("level_up")
        self._remote().poll()

        self.assertEqual(self.proxy.replies, [("level_up", False, "no animal", None)])

    def test_invalid_commands_reply_not_ok(self) -> None:
        self.proxy.push("explode")
        self.proxy.push("switch_stage")
        self.proxy.push("switch_stage", stage="unknown")
        self.proxy.push("reward", duration_ms=0)
        self.proxy.push("reward", duration_ms=60_000)
        self._remote().poll()

        self.assertEqual(len(self.proxy.replies), 5)
        self.assertFalse(any(ok for _, ok, _, _ in self.proxy.replies))
        self.assertEqual(self.controls.mock_calls, [])

    def test_failing_command_does_not_raise(self) -> None:
        self.controls.level_up.side_effect = RuntimeError("boom")
        self.proxy.push("level_up")
        self.proxy.push("level_down")
        self._remote().poll()

        self.controls.level_down.assert_called_once_with()
        self.assertEqual(self.proxy.replies[0], ("level_up", False, "boom", None))

    def test_poll_handles_a_bounded_burst(self) -> None:
        for _ in range(25):
            self.proxy.push("level_up")
        self._remote().poll()

        self.assertEqual(self.controls.level_up.call_count, 10)

    def test_close_closes_the_proxy(self) -> None:
        remote = self._remote()
        remote.poll()
        remote.poll()

        remote.close()

        self.assertTrue(self.proxy.closed)
        self.assertEqual(self.opened, 1)


if __name__ == "__main__":
    unittest.main()
