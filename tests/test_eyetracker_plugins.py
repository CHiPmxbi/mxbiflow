import unittest
from importlib.metadata import EntryPoint
from typing import Literal

from pydantic import TypeAdapter, ValidationError

from mxbiflow.driver.eyetracker import (
    ENTRY_POINT_GROUP,
    EyetrackerConfig,
    EyetrackerPlugin,
    MockEyetracker,
    MockEyetrackerModel,
)
from mxbiflow.driver.eyetracker.registry import (
    create_eyetracker,
    discover_plugins,
    eyetracker_model,
)


class FakeEyetrackerModel(EyetrackerConfig):
    type: Literal["fake"] = "fake"
    host: str = "127.0.0.1"


class FakeEyetracker(MockEyetracker):
    def __init__(self, host: str) -> None:
        super().__init__()
        self.host = host


FAKE_PLUGIN = EyetrackerPlugin(
    model=FakeEyetrackerModel, create=lambda config: FakeEyetracker(config.host)
)
NOT_A_PLUGIN = object()


class UntypedModel(EyetrackerConfig):
    pass


def _entry_point(name: str, attribute: str) -> EntryPoint:
    return EntryPoint(
        name=name, value=f"{__name__}:{attribute}", group=ENTRY_POINT_GROUP
    )


class DiscoverPluginsTests(unittest.TestCase):
    def test_the_mock_tracker_is_always_there(self) -> None:
        self.assertEqual(list(discover_plugins([])), ["mock"])

    def test_loads_a_plugin_by_its_type(self) -> None:
        plugins = discover_plugins([_entry_point("fake", "FAKE_PLUGIN")])

        self.assertEqual(sorted(plugins), ["fake", "mock"])
        self.assertIs(plugins["fake"], FAKE_PLUGIN)

    def test_rejects_an_entry_point_that_is_no_plugin(self) -> None:
        with self.assertRaisesRegex(TypeError, "not an EyetrackerPlugin"):
            discover_plugins([_entry_point("broken", "NOT_A_PLUGIN")])

    def test_rejects_two_plugins_with_one_type(self) -> None:
        with self.assertRaisesRegex(ValueError, "'fake' is provided twice"):
            discover_plugins(
                [
                    _entry_point("fake", "FAKE_PLUGIN"),
                    _entry_point("again", "FAKE_PLUGIN"),
                ]
            )

    def test_a_model_without_a_type_default_is_rejected(self) -> None:
        with self.assertRaisesRegex(TypeError, "Literal string default"):
            _ = EyetrackerPlugin(
                model=UntypedModel, create=lambda _c: MockEyetracker()
            ).type


class EyetrackerModelTests(unittest.TestCase):
    def test_validates_each_plugins_configuration(self) -> None:
        adapter = TypeAdapter(
            eyetracker_model(discover_plugins([_entry_point("fake", "FAKE_PLUGIN")]))
        )

        fake = adapter.validate_python({"type": "fake", "host": "10.0.0.5"})
        self.assertIsInstance(fake, FakeEyetrackerModel)
        self.assertEqual(fake.host, "10.0.0.5")
        self.assertIsInstance(
            adapter.validate_python({"type": "mock"}), MockEyetrackerModel
        )

    def test_only_the_mock_tracker(self) -> None:
        adapter = TypeAdapter(eyetracker_model(discover_plugins([])))

        self.assertIsInstance(
            adapter.validate_python({"type": "mock"}), MockEyetrackerModel
        )

    def test_a_type_without_a_plugin_names_the_type(self) -> None:
        for found in ([], [_entry_point("fake", "FAKE_PLUGIN")]):
            with self.subTest(plugins=len(found)):
                adapter = TypeAdapter(eyetracker_model(discover_plugins(found)))
                with self.assertRaisesRegex(
                    ValidationError,
                    "No installed eye tracker plugin provides type 'mx_eye'",
                ):
                    adapter.validate_python({"type": "mx_eye"})


class CreateEyetrackerTests(unittest.TestCase):
    def test_builds_the_tracker_with_its_plugin(self) -> None:
        plugins = discover_plugins([_entry_point("fake", "FAKE_PLUGIN")])

        tracker = create_eyetracker(FakeEyetrackerModel(host="10.0.0.5"), plugins)

        self.assertIsInstance(tracker, FakeEyetracker)
        assert isinstance(tracker, FakeEyetracker)
        self.assertEqual(tracker.host, "10.0.0.5")
        self.assertIsInstance(
            create_eyetracker(MockEyetrackerModel(), plugins), MockEyetracker
        )


if __name__ == "__main__":
    unittest.main()
