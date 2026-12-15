import json
import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


from mxbiflow.cogsoma.config.cogmote_config import (
    CogmoteConfigError,
    configuration_id,
    experiment_config,
    read_device_config,
)
from mxbiflow.cogsoma.config.session_conversion import (
    experiment_from_session_config,
    session_config_from_experiment,
)
from mxbiflow.cogsoma.config.subject_configs import SubjectWriteBack
from mxbiflow.cogsoma.dto.cogmote import (
    ExperimentConfig,
    ExperimentParameters,
    RecordingConfig,
)
from mxbiflow.cogsoma.run import cogmote_run_config
from mxbiflow.core.path import get_config_session_path, set_base_path
from mxbiflow.gameloop.detector_bridge import DetectorBridge
from mxbiflow.models.animal import AnimalConfig
from mxbiflow.models.session import SessionConfig

START = {"stage": "detect", "level": 1}
EXPERIMENT = {
    "protocol": {"id": "p1"},
    "repository": {"id": "r1"},
    "subjects": [
        {"id": "a1", "name": "Mira", "rfid_tags": ["t1"], "config": START},
        {"id": "b2", "name": "Kiwi", "rfid_tags": ["t2"], "config": START},
    ],
    "parameters": {"unknown_animal_as": "Mira"},
}


class ReadDeviceConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "config.json"

    def test_reads_the_experiment_from_the_file(self) -> None:
        self.path.write_text(
            json.dumps({"device": {"name": "mxbi3"}, "experiment": EXPERIMENT}),
            encoding="utf-8",
        )

        experiment = experiment_config(read_device_config(self.path))

        self.assertEqual(experiment.subjects[0].rfid_tags, ("t1",))

    def test_a_missing_file_is_an_error(self) -> None:
        with self.assertRaisesRegex(CogmoteConfigError, "cannot read.*config.json"):
            read_device_config(self.path)

    def test_a_file_that_is_not_a_json_object_is_an_error(self) -> None:
        for text in ("", "{", "[]"):
            self.path.write_text(text, encoding="utf-8")
            with (
                self.subTest(text),
                self.assertRaisesRegex(CogmoteConfigError, "config.json is invalid"),
            ):
                read_device_config(self.path)


class ReadExperimentConfigTests(unittest.TestCase):
    def test_no_experiment_is_an_error(self) -> None:
        for config in ({}, {"experiment": None}):
            with self.assertRaisesRegex(CogmoteConfigError, "no experiment"):
                experiment_config(config)

    def test_an_unreadable_experiment_is_an_error(self) -> None:
        with self.assertRaisesRegex(CogmoteConfigError, "invalid"):
            experiment_config({"experiment": {**EXPERIMENT, "subjects": []}})


def experiment(
    stage: str = "detect",
    level: int = 1,
    *,
    stages: dict[str, Any] | None = None,
) -> ExperimentConfig:
    return ExperimentConfig.model_validate(
        {
            "protocol": {"id": "p1"},
            "repository": {"id": "r1"},
            "subjects": [
                {
                    "id": "a1",
                    "name": "Mira",
                    "rfid_tags": ["t1"],
                    "config": {"stage": stage, "level": level, "stages": stages or {}},
                }
            ],
            "parameters": {
                "reward_type": "m_juice",
                "fullscreen": False,
                "unknown_animal_as": "Mira",
            },
        }
    )


def session_config(experiment: ExperimentConfig) -> SessionConfig:
    return session_config_from_experiment(
        experiment, experimenter="Ada", stages=("idle", "detect", "discriminate")
    )


class SessionConversionTests(unittest.TestCase):
    def test_a_configuration_survives_the_way_there_and_back(self) -> None:
        original = ExperimentConfig.model_validate(
            {
                "experiment_name": "task",
                "protocol": {"id": "p1", "name": "P"},
                "repository": {"id": "r1", "name": "R"},
                "subjects": [
                    {
                        "id": "a1",
                        "name": "Mira",
                        "rfid_tags": ["t1"],
                        "config": {
                            "stage": "detect",
                            "level": 3,
                            "stages": {"detect": {"reward_ms": 5}},
                        },
                    },
                    {"id": "b2", "name": "Kiwi", "rfid_tags": ["t2"], "config": START},
                ],
                "parameters": {
                    "reward_type": "m_juice",
                    "default_scene": "idle",
                    "fault_fallback": "detect",
                    "unknown_animal_as": "Kiwi",
                    "fullscreen": False,
                    "hide_cursor": False,
                    "send_email": True,
                    "note": "a note",
                },
                "recording": {"record_camera": True, "capture_latency_ms": 40},
                "stages": {"detect": {"default": {"reward_ms": 1}}},
            }
        )
        unset = {
            name
            for name, field in ExperimentParameters.model_fields.items()
            if getattr(original.parameters, name) == field.default
        }
        self.assertEqual(unset, set(), "a setting at its default proves nothing")

        config = session_config(original)
        returned = experiment_from_session_config(
            config,
            experiment=original.model_copy(
                update={
                    "parameters": ExperimentParameters(unknown_animal_as="Mira"),
                    "subjects": (),
                }
            ),
            subject_ids={"Mira": "a1", "Kiwi": "b2"},
        )

        self.assertEqual(config.experimenter, "Ada")
        self.assertEqual(returned, original)

    def test_maps_animals_and_parameters(self) -> None:
        config = session_config(experiment())

        [animal] = config.animals
        self.assertEqual(
            (animal.name, animal.rfid_tag, animal.stage, animal.level),
            ("Mira", "t1", "detect", 1),
        )
        self.assertEqual(config.reward_type, "m_juice")
        self.assertFalse(config.fullscreen)
        self.assertFalse(config.record_camera)
        self.assertEqual(animal.stages, {})

    def test_the_write_back_goes_to_the_configuration_by_subject_id(self) -> None:
        write_back = SubjectWriteBack.of(
            {"configuration": {"id": "c1", "name": "Default"}}, experiment()
        )

        self.assertEqual(write_back.configuration_id, "c1")
        self.assertEqual(write_back.subject_ids, {"Mira": "a1"})
        with self.assertRaisesRegex(CogmoteConfigError, "configuration ID"):
            configuration_id({"configuration": None})

    def test_the_write_back_sends_each_animals_configuration_by_subject_id(
        self,
    ) -> None:
        write_back = SubjectWriteBack(configuration_id="c1", subject_ids={"Mira": "a1"})
        session = Mock()
        session.animal_configs.return_value = (
            AnimalConfig(
                rfid_tag="t1",
                name="Mira",
                stage="detect",
                level=3,
                stages={"detect": {"reward_ms": 5}},
            ),
        )

        configs = write_back.configs(session)
        self.assertEqual(
            configs,
            {
                "a1": {
                    "stage": "detect",
                    "level": 3,
                    "stages": {"detect": {"reward_ms": 5}},
                }
            },
        )
        with patch("mxbiflow.cogsoma.config.subject_configs.Client") as client:
            write_back.send(configs)
        put = client.return_value.__enter__.return_value.write_back_subjects
        [(configuration, written)] = [call.args for call in put.call_args_list]
        self.assertEqual(configuration, "c1")
        self.assertEqual(written["a1"].stages, {"detect": {"reward_ms": 5}})

        session.animal_configs.return_value = (
            AnimalConfig(rfid_tag="t9", name="Kiwi"),
        )
        with self.assertRaisesRegex(CogmoteConfigError, "Kiwi is not a subject"):
            write_back.configs(session)

    def test_maps_the_recording_switch(self) -> None:
        recorded = experiment().model_copy(
            update={
                "recording": RecordingConfig(record_camera=True, capture_latency_ms=40)
            }
        )

        config = session_config(recorded)

        self.assertTrue(config.record_camera)
        self.assertEqual(config.capture_latency_ms, 40)
        self.assertTrue(config.with_animals(()).record_camera)

    def test_the_fallback_animal_is_mapped(self) -> None:
        config = session_config(experiment())

        self.assertEqual(config.unknown_animal_as, "Mira")

    def test_a_fallback_animal_the_configuration_lacks_is_rejected(self) -> None:
        parameters = experiment().parameters.model_copy(
            update={"unknown_animal_as": "Kiwi"}
        )

        with self.assertRaisesRegex(CogmoteConfigError, "'Kiwi'.*Mira"):
            session_config(experiment().model_copy(update={"parameters": parameters}))

    def test_unknown_stages_are_rejected(self) -> None:
        with self.assertRaisesRegex(CogmoteConfigError, "unknown stages typo"):
            session_config(experiment("typo"))
        bad_scene = experiment().model_copy(
            update={
                "parameters": experiment().parameters.model_copy(
                    update={"default_scene": "nope"}
                )
            }
        )
        with self.assertRaisesRegex(CogmoteConfigError, "nope"):
            session_config(bad_scene)
        bad_config = experiment().model_copy(update={"stages": {"gone": {}}})
        with self.assertRaisesRegex(CogmoteConfigError, "gone"):
            session_config(bad_config)
        with self.assertRaisesRegex(CogmoteConfigError, "unknown stages left"):
            session_config(experiment(stages={"left": {}}))

    def test_maps_the_stage_configurations(self) -> None:
        document = {"default": {"levels": []}}
        configured = experiment().model_copy(update={"stages": {"detect": document}})

        config = session_config(configured)

        self.assertEqual(config.stage_configs, {"detect": document})
        self.assertEqual(config.with_animals(()).stage_configs, {"detect": document})
        self.assertEqual(
            session_config(experiment()).stage_configs,
            {},
        )

    def test_per_animal_entries_in_a_stage_configuration_are_rejected(self) -> None:
        document = {"default": {"levels": []}, "Mira": {"reward_ms": 5}}
        configured = experiment().model_copy(update={"stages": {"detect": document}})

        with self.assertRaisesRegex(CogmoteConfigError, "entries Mira"):
            session_config(configured)

    def test_own_defaults_come_from_the_subjects_configuration(self) -> None:
        config = session_config(
            experiment("discriminate", 4, stages={"detect": {"reward_ms": 5}})
        )

        self.assertEqual(config.animals[0].stages, {"detect": {"reward_ms": 5}})
        self.assertEqual(
            (config.animals[0].stage, config.animals[0].level), ("discriminate", 4)
        )

    def test_a_subject_without_exactly_one_rfid_tag_is_rejected(self) -> None:
        for tags, message in (
            ([], "Kiwi .* has 0: $"),
            (["t2", "t3"], "Kiwi .* has 2: t2, t3"),
        ):
            subjects = [
                EXPERIMENT["subjects"][0],
                {"id": "b2", "name": "Kiwi", "rfid_tags": tags, "config": START},
            ]
            config = ExperimentConfig.model_validate(
                {**EXPERIMENT, "subjects": subjects}
            )
            with (
                self.subTest(tags=tags),
                self.assertRaisesRegex(CogmoteConfigError, message),
            ):
                session_config(config)


class CogmoteRunConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        self._temporary_directory = tempfile.TemporaryDirectory()
        set_base_path(Path(self._temporary_directory.name))

    def tearDown(self) -> None:
        self._temporary_directory.cleanup()

    def test_a_configuration_without_the_fallback_animal_refuses_to_start(self) -> None:
        without = {**EXPERIMENT, "parameters": {}}
        with self.assertRaisesRegex(CogmoteConfigError, "unknown_animal_as"):
            experiment_config({"experiment": without})

    def test_a_run_from_cogmote_touches_no_local_session_file(self) -> None:
        path = get_config_session_path()
        path.parent.mkdir(parents=True)
        path.write_text("{", encoding="utf-8")
        config = {
            "device": {"code": "mxbi3", "name": "mxbi3"},
            "configuration": {"id": "c1", "name": "Default"},
            "experiment": {**EXPERIMENT, "subjects": EXPERIMENT["subjects"][:1]},
        }

        with patch("mxbiflow.cogsoma.run.cogmote_hardware_config"):
            run, write_back = cogmote_run_config(("idle", "detect"), config)

        self.assertEqual(write_back.configuration_id, "c1")
        self.assertIsNone(run.store)
        self.assertEqual(run.session.animals[0].stage, "detect")
        self.assertEqual(path.read_text(encoding="utf-8"), "{")


class DetectorBridgeTagTests(unittest.TestCase):
    def test_manual_index_emits_the_tag_of_the_animal_at_it(self) -> None:
        detector = Mock()
        bridge = DetectorBridge(detector, {"t1": "Mira", "t3": "Kiwi"})

        with patch.object(bridge, "manual_emit") as manual_emit:
            bridge.manual_emit_by_index(1)
            bridge.manual_emit_by_index(2)

        manual_emit.assert_called_once_with("t3")


if __name__ == "__main__":
    unittest.main()
