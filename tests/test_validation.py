import json
import tempfile
import unittest
from pathlib import Path
from typing import Any

from pydantic import Field
from subjects import make_subject

from mxbiflow.driver import MXBIModel
from mxbiflow.models.levels import Levels
from mxbiflow.models.session_config import SessionConfig
from mxbiflow.models.stage_config import StageConfig, StageLevel
from mxbiflow.scene import Scene, SceneManager
from mxbiflow.validation import UnfitConfigError, check_hardware, check_session_config

DEFAULT: dict[str, Any] = {
    "gap_ms": 100,
    "levels": [{"id": 1, "size": 0.4}, {"id": 2, "size": 0.3}],
}


class Level(StageLevel):
    size: float = Field(gt=0, le=1)


class TouchConfig(StageConfig[Level]):
    gap_ms: int = 100


class Touch(Scene):
    config_model = TouchConfig
    progress = Levels

    def start(self) -> None: ...
    def quit(self) -> None: ...
    def handle_event(self, event: object) -> None: ...
    def update(self, dt_s: float) -> None: ...
    def draw(self, screen: object) -> None: ...


class Plain(Touch):
    config_model = None
    config_template = None
    progress = None


class CheckSessionConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.template = Path(directory.name) / "config.json"
        self.template.write_text(json.dumps({"default": DEFAULT}))
        Touch.config_template = self.template
        self.scenes = SceneManager()
        self.scenes.register([Touch, Plain])

    def check(
        self,
        stage: str = "touch",
        level: int | None = 1,
        own: dict[str, dict[str, Any]] | None = None,
        **settings: Any,
    ) -> None:
        subject = make_subject("Mira", "t1", stage=stage, level=level, stages=own)
        config = SessionConfig(
            subjects=(subject,), unknown_animal_as="Mira", **settings
        )
        check_session_config(config, self.scenes)

    def refused(self, reason: str, **kwargs: Any) -> None:
        with (
            self.subTest(kwargs),
            self.assertRaisesRegex(UnfitConfigError, f"(?s){reason}"),
        ):
            self.check(**kwargs)

    def test_a_fitting_configuration_passes(self) -> None:
        self.check()
        self.check("idle", None)
        self.check("plain", None)
        self.check(own={"touch": {"levels": [{"id": 1, "size": 0.2}]}})
        self.check(stage_configs={"touch": {**DEFAULT, "gap_ms": 5}})

    def test_every_named_stage_is_registered(self) -> None:
        for kwargs in (
            {"stage": "gone"},
            {"own": {"gone": {}}},
            {"default_scene": "gone"},
            {"fault_fallback": "gone"},
            {"stage_order": ("touch", "gone")},
            {"stage_configs": {"gone": {}}},
        ):
            self.refused(
                "unknown stages gone; .* registers idle, plain, touch", **kwargs
            )

    def test_a_default_is_checked_also_for_a_stage_no_subject_is_in(self) -> None:
        self.refused(
            "stage touch: .*gap_ms",
            stage="plain",
            level=None,
            stage_configs={"touch": {**DEFAULT, "gap_ms": "long"}},
        )
        self.template.write_text(json.dumps({"default": {}}))
        self.refused("stage touch: .*levels", stage="plain", level=None)

    def test_unknown_fields_are_refused(self) -> None:
        self.refused(
            "stage touch: .*gap_msx", stage_configs={"touch": {**DEFAULT, "gap_msx": 1}}
        )
        self.refused("Mira, stage touch: .*gap_msx", own={"touch": {"gap_msx": 1}})
        self.refused(
            "Mira, stage touch: .*sizes",
            own={"touch": {"levels": [{"id": 1, "sizes": 0.1}]}},
        )

    def test_every_problem_is_a_reason_of_its_own(self) -> None:
        with self.assertRaises(UnfitConfigError) as raised:
            self.check(stage_configs={"touch": {"gap_msx": 1}})

        self.assertEqual(
            str(raised.exception),
            "stage touch: levels Field required; "
            "stage touch: gap_msx Extra inputs are not permitted",
        )

    def test_own_defaults_are_checked_for_every_stage(self) -> None:
        self.refused(
            "Mira, stage touch: .*size",
            stage="plain",
            level=None,
            own={"touch": {"levels": [{"id": 1, "size": 2}]}},
        )
        self.refused("each with an id", own={"touch": {"levels": [{"size": 0.1}]}})
        self.refused("takes no configuration", own={"plain": {"gap_ms": 1}})

    def test_the_level_exists_in_the_configuration_the_subject_gets(self) -> None:
        self.refused("Mira, stage touch: no level 3", level=3)
        third = {"id": 3, "size": 0.1}
        self.check(level=3, own={"touch": {"levels": [third]}})
        self.check(
            level=3,
            stage_configs={"touch": {**DEFAULT, "levels": [*DEFAULT["levels"], third]}},
        )

    def test_progress_is_there_exactly_when_the_stage_has_levels(self) -> None:
        self.refused("Mira, stage touch: the stage has levels", level=None)
        for stage in ("plain", "idle"):
            self.refused(
                f"Mira, stage {stage}: the stage has no levels", stage=stage, level=1
            )

    def test_levels_need_a_level_table_and_a_table_needs_levels(self) -> None:
        class NoTable(Plain):
            progress = Levels

        class NoLevels(Touch):
            progress = None

        for scene in (NoTable, NoLevels):
            with self.subTest(scene), self.assertRaisesRegex(TypeError, "needs both"):
                self.scenes.register([scene])


class CheckHardwareTests(unittest.TestCase):
    def test_devices_that_would_not_work_are_refused(self) -> None:
        mock = {"type": "mock", "enabled": True}
        for rewarders, reason in (
            ([], "no rewarder is enabled"),
            ([{**mock, "enabled": False}], "no rewarder is enabled"),
            ([mock, mock], r"several enabled rewarders have ID \[0\]"),
        ):
            hardware = MXBIModel.model_validate(
                {"rewarders": rewarders, "detectors": [mock]}
            )
            with (
                self.subTest(reason),
                self.assertRaisesRegex(UnfitConfigError, reason),
            ):
                check_hardware(hardware)

        check_hardware(
            MXBIModel.model_validate({"rewarders": [mock], "detectors": [mock]})
        )


if __name__ == "__main__":
    unittest.main()
