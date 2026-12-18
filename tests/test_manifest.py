import io
import json
import tempfile
import unittest
from contextlib import redirect_stdout
from pathlib import Path
from typing import Any, ClassVar
from unittest.mock import Mock, patch

from pydantic import Field, ValidationError

from mxbiflow.cogsoma import print_manifest
from mxbiflow.cogsoma.dto.remote import CogsomaConfig
from mxbiflow.core.path import set_base_path
from mxbiflow.driver import MXBIModel
from mxbiflow.models.session import SessionConfig
from mxbiflow.models.stage_config import (
    StageConfig,
    StageLevel,
    for_animal,
    merge_overrides,
    overrides_of,
)
from mxbiflow.scene import Scene, SceneManager

TEMPLATE: dict[str, Any] = {
    "default": {
        "reward_ms": 100,
        "levels": [
            {"id": 1, "target_size": 0.4},
            {"id": 2, "target_size": 0.3},
        ],
    },
    "Apollo": {"levels": [{"id": 2, "target_size": 0.35}]},
}
# A stage's config.json holds the default only; an animal's own defaults are in
# its SubjectConfig.stages.
STAGE_TEMPLATE: dict[str, Any] = {"default": TEMPLATE["default"]}


class Level(StageLevel):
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
        self.assertEqual(config.level(1).target_size, 0.4)
        self.assertEqual(config.level(2).target_size, 0.35)
        self.assertEqual(
            for_animal(TouchConfig, TEMPLATE, "Bob").level(2).target_size, 0.3
        )

    def test_merged_overrides_are_validated(self) -> None:
        document = {**TEMPLATE, "Bob": {"levels": [{"id": 1, "target_size": 2}]}}
        with self.assertRaises(ValidationError):
            for_animal(TouchConfig, document, "Bob")
        with self.assertRaisesRegex(ValueError, "default"):
            for_animal(TouchConfig, {"Bob": {}}, "Bob")

    def test_level_ids_run_from_one_in_order(self) -> None:
        for ids in ([2, 1], [1, 3], [1, 1]):
            levels = [{"id": id, "target_size": 0.4} for id in ids]
            with (
                self.subTest(ids=ids),
                self.assertRaisesRegex(ValidationError, "level IDs must be 1, 2, 3"),
            ):
                TouchConfig.model_validate({"reward_ms": 1, "levels": levels})
        config = TouchConfig.model_validate(TEMPLATE["default"])
        for id in (0, 3):
            with self.assertRaisesRegex(ValueError, f"no level {id}"):
                config.level(id)

    def test_merge_replaces_other_lists(self) -> None:
        self.assertEqual(merge_overrides({"a": [1, 2]}, {"a": [3]}), {"a": [3]})

    def test_merge_keeps_the_default_untouched(self) -> None:
        default = {"a": {"b": 1, "c": 2}}
        self.assertEqual(
            merge_overrides(default, {"a": {"c": 3}}), {"a": {"b": 1, "c": 3}}
        )
        self.assertEqual(default, {"a": {"b": 1, "c": 2}})

    def test_levels_without_an_id_cannot_be_merged(self) -> None:
        for levels in ([{"target_size": 0.3}], {"1": {}}, [1]):
            with self.subTest(levels), self.assertRaisesRegex(ValueError, "an id"):
                merge_overrides(TEMPLATE["default"], {"levels": levels})

    def test_overrides_are_what_differs_from_the_default(self) -> None:
        default = TEMPLATE["default"]
        own = {
            "levels": [{"id": 2, "target_size": 0.35}, {"id": 3, "target_size": 0.2}]
        }
        changed = merge_overrides(default, own)
        self.assertEqual([row["id"] for row in changed["levels"]], [1, 2, 3])
        self.assertEqual(changed["levels"][0], {"id": 1, "target_size": 0.4})
        self.assertEqual(overrides_of(changed, default), own)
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
                cogmote = {**TEMPLATE["default"], "reward_ms": 5}
                context.session.config = SessionConfig(stage_configs={"touch": cogmote})
                self.assertEqual(Touch.config_document(), {"default": cogmote})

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
            with self.assertRaisesRegex(ValueError, "Apollo.*SubjectConfig.stages"):
                Touch.config_default({})


class DescribeTests(unittest.TestCase):
    def test_the_manifest_is_printed_without_a_run(self) -> None:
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
            with redirect_stdout(out):
                print_manifest(scenes)

        manifest = json.loads(out.getvalue())
        self.assertEqual(manifest["manifest_version"], 5)
        self.assertEqual(manifest["framework"], "mxbiflow")
        self.assertEqual(manifest["session"], SessionConfig.model_json_schema())
        self.assertEqual(manifest["hardware"], MXBIModel.model_json_schema())
        self.assertEqual(manifest["cogsoma_config"], CogsomaConfig.model_json_schema())
        self.assertEqual(
            (manifest["name"], manifest["version"]), ("touch-task", "1.4.0")
        )
        touch, plain = manifest["stages"]
        self.assertEqual(touch["name"], "touch")
        self.assertEqual(touch["title"], "Touchscreen training")
        self.assertEqual(touch["description"], "Touch a single target.")
        self.assertEqual(touch["levels"], [{"id": 1}, {"id": 2}])
        self.assertEqual(touch["schema"], TouchConfig.model_json_schema())
        self.assertEqual(touch["template"], STAGE_TEMPLATE["default"])
        self.assertEqual(plain["title"], "Plain")
        self.assertEqual(plain["levels"], [{"id": 1}, {"id": 2}, {"id": 3}])
        self.assertIsNone(plain["schema"])

    def test_the_session_schema_marks_what_is_picked(self) -> None:
        schema = SessionConfig.model_json_schema()
        markers = {
            name: {key: value for key, value in field.items() if key.startswith("x-")}
            for definition in (schema, *schema["$defs"].values())
            for name, field in definition.get("properties", {}).items()
        }

        self.assertEqual(
            {name: marker for name, marker in markers.items() if marker},
            {
                "id": {"x-cogmatrix": "subject"},
                "default_scene": {"x-mxbi-stage": True},
                "fault_fallback": {"x-mxbi-stage": True},
                "stage": {"x-mxbi-stage": True},
                "unknown_animal_as": {"x-mxbi-subject": True},
            },
        )

    def test_the_remote_schema_says_which_fields_cogmote_fills_in(self) -> None:
        definitions = CogsomaConfig.model_json_schema()["$defs"]

        def fields(model: str, keyword: str) -> dict[str, object]:
            return {
                name: field[keyword]
                for name, field in definitions[model]["properties"].items()
                if keyword in field
            }

        self.assertEqual(
            fields("CogmoteConfig", "readOnly"),
            {"configuration_id": True, "revision": True, "device_name": True},
        )
        self.assertEqual(
            fields("CogMatrixConfig", "readOnly"), {"url": True, "operator": True}
        )
        self.assertEqual(
            fields("CogMatrixConfig", "x-cogmatrix"),
            {"protocol": "protocol", "repository": "repository"},
        )


if __name__ == "__main__":
    unittest.main()
