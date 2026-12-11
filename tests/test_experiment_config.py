import io
import json
import subprocess
import sys
import unittest
from contextlib import redirect_stdout

from pydantic import ValidationError

from mxbiflow import __main__ as cli
from mxbiflow.cogsoma.dto.cogmote import ExperimentConfig, experiment_config_schema
from mxbiflow.models.progress import Progress
from mxbiflow.models.reward import RewardEnum


class ExperimentConfigTests(unittest.TestCase):
    def test_parses_the_cogmote_config(self) -> None:
        config = ExperimentConfig.model_validate(
            {
                "experiment_name": "chip-std-task",
                "protocol": {"id": "p1", "name": "Habituation"},
                "repository": {"id": "r1"},
                "subjects": [
                    {
                        "id": "a1",
                        "name": "Alice",
                        "rfid_tags": ["0001"],
                        "settings": {"stages": {"habituation": {"reward_ms": 5}}},
                        "progress": {"stage": "habituation", "level": 2},
                    },
                    {"id": "b2"},
                ],
                "parameters": {
                    "reward_type": "m_juice",
                    "fullscreen": False,
                    "unknown_animal_as": "Alice",
                },
            }
        )

        self.assertEqual(config.subjects[0].rfid_tags, ("0001",))
        self.assertEqual(
            config.subjects[0].settings.stages, {"habituation": {"reward_ms": 5}}
        )
        self.assertEqual(
            config.subjects[0].progress, {"stage": "habituation", "level": 2}
        )
        self.assertIsNone(config.subjects[1].progress)
        self.assertEqual(config.parameters.reward_type, RewardEnum.M_JUICE)
        self.assertFalse(config.parameters.fullscreen)
        self.assertTrue(config.parameters.hide_cursor)

    def test_rejects_invalid_configs(self) -> None:
        refs = {"protocol": {"id": "p1"}, "repository": {"id": "r1"}}
        for data in [
            {"subjects": [{"id": "a1"}]},
            {**refs, "protocol": {"id": ""}, "subjects": [{"id": "a1"}]},
            {**refs, "subjects": []},
            {**refs, "subjects": [{"id": ""}]},
            {**refs, "subjects": [{"id": "a1", "settings": {"stages": []}}]},
            {
                **refs,
                "subjects": [{"id": "a1"}, {"id": "a1"}],
            },
            {
                **refs,
                "subjects": [{"id": "a1"}],
                "parameters": {"reward_type": "x", "unknown_animal_as": "a"},
            },
            {**refs, "subjects": [{"id": "a1"}]},
            {**refs, "subjects": [{"id": "a1"}], "parameters": {}},
            {
                **refs,
                "subjects": [{"id": "a1"}],
                "parameters": {"unknown_animal_as": ""},
            },
        ]:
            with self.subTest(data=data), self.assertRaises(ValidationError):
                ExperimentConfig.model_validate(data)

    def test_schema_is_self_contained(self) -> None:
        schema = experiment_config_schema()

        self.assertEqual(
            schema["$schema"], "https://json-schema.org/draft/2020-12/schema"
        )
        self.assertNotIn("$ref", json.dumps(schema))
        self.assertNotIn("$defs", schema)
        animal = schema["properties"]["subjects"]["items"]
        self.assertTrue(animal["properties"]["name"]["readOnly"])
        self.assertTrue(animal["properties"]["rfid_tags"]["readOnly"])
        self.assertEqual(animal["required"], ["id"])
        self.assertTrue(schema["properties"]["subjects"]["readOnly"])
        reward = schema["properties"]["parameters"]["properties"]["reward_type"]
        self.assertEqual(reward["enum"], [member.value for member in RewardEnum])
        self.assertEqual(reward["default"], "agum_one_fifth")
        self.assertEqual(
            schema["required"], ["protocol", "repository", "subjects", "parameters"]
        )
        self.assertEqual(schema["properties"]["protocol"]["x-cogmatrix"], "protocol")
        self.assertEqual(
            schema["properties"]["repository"]["x-cogmatrix"], "repository"
        )
        self.assertEqual(animal["properties"]["id"]["x-cogmatrix"], "subject")

    def test_schema_marks_stage_fields_and_order(self) -> None:
        schema = experiment_config_schema()

        animal = schema["properties"]["subjects"]["items"]
        parameters = schema["properties"]["parameters"]
        progress = animal["properties"]["progress"]
        self.assertTrue(progress["x-cogmote-maintained"])
        self.assertTrue(progress["properties"]["stage"]["x-mxbi-stage"])
        self.assertEqual(progress["required"], ["stage"])
        self.assertIn("stages", animal["properties"]["settings"]["properties"])
        self.assertTrue(parameters["properties"]["default_scene"]["x-mxbi-stage"])
        self.assertTrue(parameters["properties"]["fault_fallback"]["x-mxbi-stage"])
        self.assertTrue(parameters["properties"]["unknown_animal_as"]["x-mxbi-subject"])
        self.assertEqual(parameters["required"], ["unknown_animal_as"])
        self.assertEqual(schema["x-mxbi-order"], list(schema["properties"]))
        self.assertEqual(animal["x-mxbi-order"], list(animal["properties"]))
        self.assertEqual(
            parameters["x-mxbi-order"][:3],
            ["reward_type", "default_scene", "fault_fallback"],
        )

    def test_the_schema_declares_the_experiments_progress(self) -> None:
        class Tuned(Progress):
            frequency_hz: float = 1000.0

        progress = experiment_config_schema(Tuned)["properties"]["subjects"]["items"][
            "properties"
        ]["progress"]

        self.assertEqual(
            list(progress["properties"]), ["stage", "level", "frequency_hz"]
        )
        self.assertNotIn("$schema", progress)

    def test_cli_output_is_only_the_schema(self) -> None:
        result = subprocess.run(
            [sys.executable, "-m", "mxbiflow", "schema"],
            capture_output=True,
            check=True,
            text=True,
        )

        self.assertEqual(json.loads(result.stdout), experiment_config_schema())

    def test_cli_prints_the_schema(self) -> None:
        output = io.StringIO()
        with redirect_stdout(output):
            cli.main(["schema"])

        self.assertEqual(json.loads(output.getvalue()), experiment_config_schema())


if __name__ == "__main__":
    unittest.main()
