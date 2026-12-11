import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import Mock, patch

from pydantic import BaseModel, Field, ValidationError

from mxbiflow import run
from mxbiflow.cogsoma.dto.schema import inlined_json_schema
from mxbiflow.core.path import set_base_path
from mxbiflow.models.session import SessionConfig
from mxbiflow.models.stage_config import (
    StageConfig,
    for_animal,
    merge_overrides,
    overrides_of,
)
from mxbiflow.scene import Scene, SceneManager

TEMPLATE: dict[str, Any] = {
    "default": {
        "reward_ms": 100,
        "levels": {
            "2": {"target_size": 0.3},
            "1": {"target_size": 0.4},
        },
    },
    "Apollo": {"levels": {"2": {"target_size": 0.35}}},
}
# A stage's config.json holds the default only; an animal's own defaults are in
# its AnimalConfig.stages (#307).
STAGE_TEMPLATE: dict[str, Any] = {"default": TEMPLATE["default"]}


class Level(BaseModel):
    target_size: float = Field(gt=0, le=1, title="Target size")


class TouchConfig(StageConfig[Level]):
    reward_ms: int = Field(gt=0, title="Reward", json_schema_extra={"unit": "ms"})


class Touch(Scene):
    title = "Touchscreen training"
    description = "Touch a single target."
    config_model = TouchConfig

    def start(self) -> None: ...
    def quit(self) -> None: ...
    def handle_event(self, event: object) -> None: ...
    def update(self, dt_s: float) -> None: ...
    def draw(self, screen: object) -> None: ...


class Plain(Touch):
    title = ""
    description = ""
    config_model = None
    config_template = None
    level_table: ClassVar[dict[str, list[int]]] = {"default": [1, 2, 3]}


class StageConfigTests(unittest.TestCase):
    def test_overrides_merge_over_the_default(self) -> None:
        config = for_animal(TouchConfig, TEMPLATE, "Apollo")
        self.assertEqual(config.reward_ms, 100)
        self.assertEqual(config.levels[1].target_size, 0.4)
        self.assertEqual(config.levels[2].target_size, 0.35)
        self.assertEqual(
            for_animal(TouchConfig, TEMPLATE, "Bob").levels[2].target_size, 0.3
        )

    def test_merged_overrides_are_validated(self) -> None:
        document = {**TEMPLATE, "Bob": {"levels": {"1": {"target_size": 2}}}}
        with self.assertRaises(ValidationError):
            for_animal(TouchConfig, document, "Bob")
        with self.assertRaisesRegex(ValueError, "default"):
            for_animal(TouchConfig, {"Bob": {}}, "Bob")

    def test_merge_keeps_the_default_untouched(self) -> None:
        default = {"a": {"b": 1, "c": 2}}
        self.assertEqual(
            merge_overrides(default, {"a": {"c": 3}}), {"a": {"b": 1, "c": 3}}
        )
        self.assertEqual(default, {"a": {"b": 1, "c": 2}})

    def test_schema_marks_the_level_table(self) -> None:
        schema = inlined_json_schema(TouchConfig)
        levels = schema["properties"]["levels"]
        self.assertTrue(levels["x-mxbi-levels"])
        self.assertEqual(levels["propertyNames"]["type"], "string")
        self.assertEqual(schema["properties"]["reward_ms"]["unit"], "ms")

    def test_overrides_are_what_differs_from_the_default(self) -> None:
        default = TEMPLATE["default"]
        changed = merge_overrides(default, {"levels": {"2": {"target_size": 0.35}}})
        self.assertEqual(
            overrides_of(changed, default), {"levels": {"2": {"target_size": 0.35}}}
        )
        self.assertEqual(overrides_of(default, default), {})
        self.assertEqual(overrides_of({"new": 1}, {}), {"new": 1})

    def test_config_document_prefers_the_cogmote_document(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            Touch.config_template = Path(tmp) / "config.json"
            Touch.config_template.write_text(json.dumps(STAGE_TEMPLATE))
            context = Mock()
            context.session.config = SessionConfig()
            context.session.stage_config_document.return_value = {}
            with patch("mxbiflow.core.context.get_mxbiflow", return_value=context):
                self.assertEqual(Touch.config_document(), STAGE_TEMPLATE)
                cogmote = {"default": {**TEMPLATE["default"], "reward_ms": 5}}
                context.session.config = SessionConfig(stage_configs={"touch": cogmote})
                self.assertEqual(Touch.config_document(), cogmote)

    def test_config_document_takes_the_animals_own_defaults(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            Touch.config_template = Path(tmp) / "config.json"
            Touch.config_template.write_text(json.dumps(STAGE_TEMPLATE))
            context = Mock()
            context.session.config = SessionConfig()
            context.session.stage_config_document.return_value = {
                "alice": {"reward_ms": 9}
            }
            with patch("mxbiflow.core.context.get_mxbiflow", return_value=context):
                document = Touch.config_document()

        context.session.stage_config_document.assert_called_once_with("touch")
        self.assertEqual(document, {**STAGE_TEMPLATE, "alice": {"reward_ms": 9}})

    def test_per_animal_entries_in_a_template_are_refused(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            Touch.config_template = Path(tmp) / "config.json"
            Touch.config_template.write_text(json.dumps(TEMPLATE))
            with self.assertRaisesRegex(ValueError, "Apollo.*AnimalConfig.stages"):
                Touch.config_default({})


class DescribeTests(unittest.TestCase):
    def test_describe_prints_the_manifest_without_a_run(self) -> None:
        with tempfile.TemporaryDirectory() as tmp:
            base = Path(tmp)
            (base / "pyproject.toml").write_text(
                '[project]\nname = "touch-task"\nversion = "1.4.0"\n'
            )
            Touch.config_template = base / "config.json"
            Touch.config_template.write_text(json.dumps(STAGE_TEMPLATE))
            set_base_path(base)
            scenes = SceneManager()
            scenes.register([Touch, Plain])
            out = io.StringIO()
            with (
                patch.object(run, "run_locally", side_effect=AssertionError),
                patch.object(run, "run_from_cogmote", side_effect=AssertionError),
                redirect_stdout(out),
            ):
                run.run_experiment(scenes, argv=["--describe"])

        manifest = json.loads(out.getvalue())
        self.assertEqual(manifest["manifest_version"], 2)
        self.assertEqual(manifest["framework"], "mxbiflow")
        for removed in ("config_schema", "hardware_schema", "mxbiflow_version"):
            self.assertNotIn(removed, manifest)
        settings = {setting["key"]: setting for setting in manifest["settings"]}
        self.assertEqual(settings["hardware"]["scope"], "device")
        self.assertEqual(settings["session"]["scope"], "run")
        self.assertEqual(
            (manifest["name"], manifest["version"]), ("touch-task", "1.4.0")
        )
        subject = settings["session"]["schema"]["properties"]["subjects"]["items"]
        own = subject["properties"]["config"]["properties"]["stages"]
        # One optional property per stage with a schema, every field optional (#307).
        self.assertEqual(list(own["properties"]), ["touch"])
        self.assertFalse(own["additionalProperties"])
        self.assertNotIn("required", json.dumps(own))
        self.assertIn("reward_ms", own["properties"]["touch"]["properties"])
        touch, plain = manifest["stages"]
        self.assertEqual(touch["name"], "touch")
        self.assertEqual(touch["title"], "Touchscreen training")
        self.assertEqual(touch["description"], "Touch a single target.")
        self.assertEqual(
            touch["levels"],
            [{"id": 1, "target_size": 0.4}, {"id": 2, "target_size": 0.3}],
        )
        self.assertTrue(touch["schema"]["properties"]["levels"]["x-mxbi-levels"])
        self.assertEqual(touch["template"], STAGE_TEMPLATE)
        self.assertEqual(plain["title"], "Plain")
        self.assertEqual(plain["levels"], [{"id": 1}, {"id": 2}, {"id": 3}])
        self.assertIsNone(plain["schema"])
        hardware = settings["hardware"]["schema"]
        self.assertEqual(
            set(hardware["properties"]),
            {
                "screen_size",
                "rewarders",
                "detectors",
                "eyetrackers",
                "frequency_response_table",
            },
        )
        self.assertNotIn("$defs", hardware)
        self.assertNotIn("$ref", json.dumps(hardware))
        self.assertEqual(
            hardware["properties"]["detectors"]["items"]["discriminator"],
            {"propertyName": "type"},
        )


if __name__ == "__main__":
    unittest.main()
