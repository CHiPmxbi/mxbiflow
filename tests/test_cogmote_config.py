import os
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


from mxbiflow.cogsoma.config.cogmote_config import (
    CogmoteConfigError,
    experiment_config,
    read_cogmote_config,
    session_config_from_experiment,
    subject_ids,
    tracks_progress,
)
from mxbiflow.cogsoma.dto.cogmote import ExperimentConfig, RecordingConfig
from mxbiflow.cogsoma.run import cogmote_run_config
from mxbiflow.core.path import get_config_session_path, set_base_path
from mxbiflow.gameloop.detector_bridge import DetectorBridge
from mxbiflow.models.progress import Progress

EXPERIMENT = {
    "protocol": {"id": "p1"},
    "repository": {"id": "r1"},
    "subjects": [
        {"id": "a1", "name": "Mira", "rfid_tags": ["t1"]},
        {"id": "b2", "name": "Kiwi", "rfid_tags": ["t2"]},
    ],
    "parameters": {"unknown_animal_as": "Mira"},
}


def client(config: dict[str, object]) -> Mock:
    fake = Mock()
    fake.get_config.return_value = config
    return fake


class ReadExperimentConfigTests(unittest.TestCase):
    def test_reads_the_experiment_from_the_device_config(self) -> None:
        experiment = experiment_config(
            read_cogmote_config(
                client(
                    {
                        "device": {"code": "mxbi3", "name": "mxbi3"},
                        "experiment": EXPERIMENT,
                    }
                )
            )
        )

        self.assertEqual(experiment.subjects[0].rfid_tags, ("t1",))

    def test_no_experiment_is_an_error(self) -> None:
        for config in ({}, {"experiment": None}):
            with self.assertRaisesRegex(CogmoteConfigError, "no experiment"):
                experiment_config(config)

    def test_an_unreadable_experiment_is_an_error(self) -> None:
        with self.assertRaisesRegex(CogmoteConfigError, "invalid"):
            experiment_config({"experiment": {**EXPERIMENT, "subjects": []}})

    def test_unreachable_cogmote_is_an_error(self) -> None:
        broken = Mock()
        broken.get_config.side_effect = ConnectionError("refused")
        with self.assertRaisesRegex(CogmoteConfigError, "refused"):
            read_cogmote_config(broken)


def experiment(
    stage: str = "detect",
    level: int = 1,
    *,
    progress: dict[str, Any] | None = None,
    settings: dict[str, Any] | None = None,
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
                    "settings": settings or {},
                    "progress": progress or {"stage": stage, "level": level},
                }
            ],
            "parameters": {
                "reward_type": "m_juice",
                "fullscreen": False,
                "unknown_animal_as": "Mira",
            },
        }
    )


class SessionConfigFromExperimentTests(unittest.TestCase):
    stages = ("idle", "detect", "discriminate")

    def test_maps_animals_and_parameters(self) -> None:
        config = session_config_from_experiment(experiment(), stages=self.stages)

        [animal] = config.animals
        self.assertEqual(
            (animal.name, animal.rfid_tag, animal.stage, animal.level),
            ("Mira", "t1", "detect", 1),
        )
        self.assertEqual(config.reward_type, "m_juice")
        self.assertFalse(config.fullscreen)
        self.assertFalse(config.record_camera)
        self.assertEqual(animal.progress, {"stage": "detect", "level": 1})

    def test_the_subjects_give_their_ids_and_whether_progress_is_tracked(
        self,
    ) -> None:
        subjects = experiment().subjects

        self.assertEqual(subject_ids(subjects), {"Mira": "a1"})
        self.assertTrue(tracks_progress(subjects))
        self.assertFalse(tracks_progress(()))

    def test_maps_the_recording_switch(self) -> None:
        recorded = experiment().model_copy(
            update={
                "recording": RecordingConfig(record_camera=True, capture_latency_ms=40)
            }
        )

        config = session_config_from_experiment(recorded, stages=self.stages)

        self.assertTrue(config.record_camera)
        self.assertEqual(config.capture_latency_ms, 40)
        self.assertTrue(config.with_animals(()).record_camera)

    def test_the_fallback_animal_is_mapped(self) -> None:
        config = session_config_from_experiment(experiment(), stages=self.stages)

        self.assertEqual(config.unknown_animal_as, "Mira")

    def test_a_fallback_animal_the_configuration_lacks_is_rejected(self) -> None:
        parameters = experiment().parameters.model_copy(
            update={"unknown_animal_as": "Kiwi"}
        )

        with self.assertRaisesRegex(CogmoteConfigError, "'Kiwi'.*Mira"):
            session_config_from_experiment(
                experiment().model_copy(update={"parameters": parameters}),
                stages=self.stages,
            )

    def test_unknown_stages_are_rejected(self) -> None:
        with self.assertRaisesRegex(CogmoteConfigError, "unknown stages typo"):
            session_config_from_experiment(experiment("typo"), stages=self.stages)
        bad_scene = experiment().model_copy(
            update={
                "parameters": experiment().parameters.model_copy(
                    update={"default_scene": "nope"}
                )
            }
        )
        with self.assertRaisesRegex(CogmoteConfigError, "nope"):
            session_config_from_experiment(bad_scene, stages=self.stages)
        bad_config = experiment().model_copy(update={"stages": {"gone": {}}})
        with self.assertRaisesRegex(CogmoteConfigError, "gone"):
            session_config_from_experiment(bad_config, stages=self.stages)
        with self.assertRaisesRegex(CogmoteConfigError, "unknown stages left"):
            session_config_from_experiment(
                experiment(settings={"stages": {"left": {}}}), stages=self.stages
            )

    def test_maps_the_stage_configurations(self) -> None:
        document = {"default": {"levels": {}}}
        configured = experiment().model_copy(update={"stages": {"detect": document}})

        config = session_config_from_experiment(configured, stages=self.stages)

        self.assertEqual(config.stage_configs, {"detect": document})
        self.assertEqual(config.with_animals(()).stage_configs, {"detect": document})
        self.assertEqual(
            session_config_from_experiment(
                experiment(), stages=self.stages
            ).stage_configs,
            {},
        )

    def test_per_animal_entries_in_a_stage_configuration_are_rejected(self) -> None:
        document = {"default": {"levels": {}}, "Mira": {"reward_ms": 5}}
        configured = experiment().model_copy(update={"stages": {"detect": document}})

        with self.assertRaisesRegex(CogmoteConfigError, "entries Mira"):
            session_config_from_experiment(configured, stages=self.stages)

    def test_overrides_come_from_the_subjects_settings(self) -> None:
        config = session_config_from_experiment(
            experiment(settings={"stages": {"detect": {"reward_ms": 5}}}),
            stages=self.stages,
        )

        self.assertEqual(
            config.animals[0].stage_overrides, {"detect": {"reward_ms": 5}}
        )

    def test_the_experiments_progress_model_validates_the_progress(self) -> None:
        class Tuned(Progress):
            frequency_hz: float = 1000.0

        config = session_config_from_experiment(
            experiment(
                progress={"stage": "discriminate", "level": 4, "frequency_hz": 800}
            ),
            stages=self.stages,
            progress_model=Tuned,
        )

        self.assertEqual(
            config.animals[0].progress,
            {"stage": "discriminate", "level": 4, "frequency_hz": 800.0},
        )
        self.assertEqual(
            (config.animals[0].stage, config.animals[0].level), ("discriminate", 4)
        )
        with self.assertRaisesRegex(CogmoteConfigError, "progress of Mira"):
            session_config_from_experiment(
                experiment(progress={"stage": "detect", "frequency_hz": "x"}),
                stages=self.stages,
                progress_model=Tuned,
            )

    def test_without_progress_the_only_stage_starts_at_level_0(self) -> None:
        untracked = ExperimentConfig.model_validate(
            {
                **EXPERIMENT,
                "subjects": [{"id": "a1", "name": "Mira", "rfid_tags": ["t1"]}],
            }
        )

        config = session_config_from_experiment(untracked, stages=("idle", "detect"))

        self.assertFalse(tracks_progress(untracked.subjects))
        self.assertEqual(
            (config.animals[0].stage, config.animals[0].level), ("detect", 0)
        )
        with self.assertRaisesRegex(CogmoteConfigError, "registers 2 stages"):
            session_config_from_experiment(untracked, stages=self.stages)

    def test_progress_on_some_subjects_only_is_rejected(self) -> None:
        mixed = ExperimentConfig.model_validate(
            {
                **EXPERIMENT,
                "subjects": [
                    {
                        "id": "a1",
                        "name": "Mira",
                        "rfid_tags": ["t1"],
                        "progress": {"stage": "detect"},
                    },
                    {"id": "b2", "name": "Kiwi", "rfid_tags": ["t2"]},
                ],
            }
        )

        with self.assertRaisesRegex(CogmoteConfigError, "only some subjects"):
            session_config_from_experiment(mixed, stages=self.stages)

    def test_a_subject_without_exactly_one_rfid_tag_is_rejected(self) -> None:
        for tags, message in (
            ([], "Kiwi .* has 0: $"),
            (["t2", "t3"], "Kiwi .* has 2: t2, t3"),
        ):
            subjects = [
                EXPERIMENT["subjects"][0],
                {"id": "b2", "name": "Kiwi", "rfid_tags": tags},
            ]
            config = ExperimentConfig.model_validate(
                {**EXPERIMENT, "subjects": subjects}
            )
            with (
                self.subTest(tags=tags),
                self.assertRaisesRegex(CogmoteConfigError, message),
            ):
                session_config_from_experiment(config, stages=self.stages)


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
            "experiment": {
                **EXPERIMENT,
                "subjects": [{"id": "a1", "name": "Mira", "rfid_tags": ["t1"]}],
            },
        }

        with patch("mxbiflow.cogsoma.run.cogmote_hardware_config"):
            run = cogmote_run_config(("idle", "detect"), client(config))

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
