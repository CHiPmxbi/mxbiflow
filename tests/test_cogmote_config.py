import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch
from uuid import UUID

from subjects import make_subject

from mxbiflow.cogsoma.cogmatrix.target import cogmatrix_target
from mxbiflow.cogsoma.cogmote.subject_configs import SubjectWriteBack
from mxbiflow.cogsoma.dto.remote import CogMatrixConfig, RemoteSessionConfig
from mxbiflow.cogsoma.errors import CogmoteConfigError
from mxbiflow.cogsoma.start import read_config
from mxbiflow.cogsoma.subject_ids import subject_ids
from mxbiflow.core.config_store import InvalidConfigError
from mxbiflow.core.configuration import Configuration
from mxbiflow.gameloop.detector_bridge import DetectorBridge
from mxbiflow.models.session import SessionConfig

PROTOCOL, REPOSITORY, MIRA = (str(UUID(int=n)) for n in (1, 2, 3))
EXPERIMENT_CONFIG: dict[str, Any] = {
    "session": {
        "experimenter": "Ada",
        "subjects": [
            {
                "id": MIRA,
                "name": "Mira",
                "rfid_tag": "t1",
                "config": {"stage": "detect", "level": 1},
            }
        ],
        "unknown_animal_as": "Mira",
    },
    "hardware": {
        "rewarders": [{"type": "mock", "enabled": True}],
        "detectors": [{"type": "mock", "enabled": True}],
    },
}
COGSOMA_CONFIG: dict[str, Any] = {
    "cogmote": {"configuration_id": "c1", "device_name": "Rig 3"},
    "cogmatrix": {
        "url": "https://matrix.example/api/graphql",
        "operator": {"issuer": "https://id.example", "subject": "u1"},
        "protocol": {"id": PROTOCOL, "name": "P"},
        "repository": {"id": REPOSITORY, "name": "R"},
    },
    "camera": {"capture_latency_ms": 40},
}
CONFIGURATION = {
    "experiment_config": EXPERIMENT_CONFIG,
    "cogsoma_config": COGSOMA_CONFIG,
}


def cogsoma_with(section: str, **changes: object) -> dict[str, Any]:
    """``CONFIGURATION`` with ``changes`` in one section of ``cogsoma_config``."""
    changed = {**COGSOMA_CONFIG[section], **changes}
    return {**CONFIGURATION, "cogsoma_config": {**COGSOMA_CONFIG, section: changed}}


class ConfigurationFileTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "config" / "run.json"

    def test_a_configuration_survives_the_file(self) -> None:
        configuration = Configuration.model_validate(EXPERIMENT_CONFIG)

        configuration.write(self.path)

        self.assertEqual(read_config(self.path), configuration)

    def test_a_file_from_cogmote_has_both_parts(self) -> None:
        self.path.parent.mkdir()
        self.path.write_text(json.dumps(CONFIGURATION), encoding="utf-8")

        configuration = read_config(self.path)

        self.assertEqual(
            configuration, RemoteSessionConfig.model_validate(CONFIGURATION)
        )

    def test_a_missing_file_is_refused(self) -> None:
        with self.assertRaisesRegex(InvalidConfigError, "cannot read.*run.json"):
            read_config(self.path)

    def test_an_invalid_file_is_refused(self) -> None:
        self.path.parent.mkdir()
        session = EXPERIMENT_CONFIG["session"]
        for data, reason in (
            ([], "should be a valid dictionary"),
            ({"session": session}, "hardware"),
            ({**CONFIGURATION, "revision": "r1"}, "revision"),
            ({"cogsoma_config": COGSOMA_CONFIG}, "experiment_config"),
            ({"experiment_config": EXPERIMENT_CONFIG}, "experiment_config"),
            ({**EXPERIMENT_CONFIG, "cogsoma_config": COGSOMA_CONFIG}, "session"),
            ({**EXPERIMENT_CONFIG, "session": {**session, "notes": ""}}, "notes"),
            (
                {
                    **EXPERIMENT_CONFIG,
                    "session": {
                        **session,
                        "subjects": [{**session["subjects"][0], "rfid_tags": []}],
                    },
                },
                "rfid_tags",
            ),
        ):
            self.path.write_text(json.dumps(data), encoding="utf-8")
            with (
                self.subTest(reason),
                self.assertRaisesRegex(InvalidConfigError, f"(?s)invalid.*{reason}"),
            ):
                read_config(self.path)

    def test_mxbiflow_alone_takes_no_file_from_cogmote(self) -> None:
        self.path.parent.mkdir()
        self.path.write_text(json.dumps(CONFIGURATION), encoding="utf-8")

        with self.assertRaisesRegex(InvalidConfigError, "cogsoma_config"):
            Configuration.read(self.path)

    def test_an_invalid_cogsoma_config_is_refused(self) -> None:
        self.path.parent.mkdir()
        for data, reason in (
            (cogsoma_with("cogmote", configuration_id=""), "configuration_id"),
            (cogsoma_with("cogmote", device_name=None), "device_name"),
            (cogsoma_with("cogmote", revision="r1"), "revision"),
            (cogsoma_with("cogmatrix", repository={"name": "R"}), "repository.id"),
            (cogsoma_with("camera", capture_latency_ms=-1), "capture_latency_ms"),
        ):
            self.path.write_text(json.dumps(data), encoding="utf-8")
            with (
                self.subTest(reason),
                self.assertRaisesRegex(InvalidConfigError, f"(?s)invalid.*{reason}"),
            ):
                read_config(self.path)


class CogMatrixTargetTests(unittest.TestCase):
    def test_a_run_to_record_needs_its_cogmatrix_records(self) -> None:
        config = COGSOMA_CONFIG["cogmatrix"]
        for changes, reason in (
            ({"protocol": None}, "choose a protocol"),
            ({"repository": None}, "choose a repository"),
            ({"operator": None}, "url and cogsoma_config.cogmatrix.operator"),
            ({"url": None}, "url and cogsoma_config.cogmatrix.operator"),
        ):
            with (
                self.subTest(reason),
                self.assertRaisesRegex(CogmoteConfigError, reason),
            ):
                cogmatrix_target(
                    CogMatrixConfig.model_validate({**config, **changes}),
                    {"Mira": UUID(MIRA)},
                )

    def test_every_subject_needs_its_id_to_be_written_back(self) -> None:
        with self.assertRaisesRegex(CogmoteConfigError, "no CogMatrix ID for Kiwi"):
            subject_ids(
                SessionConfig(
                    subjects=(
                        make_subject("Mira", "t1", id=UUID(MIRA)),
                        make_subject("Kiwi", "t2"),
                    ),
                    unknown_animal_as="Mira",
                )
            )
        with self.assertRaisesRegex(CogmoteConfigError, "no subjects"):
            subject_ids(SessionConfig())

    def test_the_target_is_what_the_run_is_recorded_with(self) -> None:
        configuration = RemoteSessionConfig.model_validate(CONFIGURATION)

        target = cogmatrix_target(
            configuration.cogsoma_config.cogmatrix,
            subject_ids(configuration.experiment_config.session),
        )

        self.assertEqual(target.subject_ids, (UUID(MIRA),))
        self.assertEqual(str(target.protocol_id), PROTOCOL)
        self.assertEqual(str(target.repository_id), REPOSITORY)


class SubjectWriteBackTests(unittest.TestCase):
    def test_sends_each_animals_configuration_by_subject_id(self) -> None:
        write_back = SubjectWriteBack(
            configuration_id="c1", subject_ids={"Mira": UUID(MIRA)}
        )
        own = {"detect": {"reward_ms": 5}}
        session = Mock()
        session.subjects.return_value = (
            make_subject("Mira", "t1", stage="detect", level=3, stages=own),
        )

        configs = write_back.configs(session)
        self.assertEqual(
            {id: c.model_dump() for id, c in configs.items()},
            {MIRA: {"stage": "detect", "level": 3, "stages": own}},
        )
        with patch(
            "mxbiflow.cogsoma.cogmote.subject_configs.SubjectConfigs"
        ) as cogmote:
            write_back.send(configs)
        put = cogmote.return_value.__enter__.return_value.write_back
        [(configuration, written)] = [call.args for call in put.call_args_list]
        self.assertEqual(configuration, "c1")
        self.assertEqual(written[MIRA].stages, own)

        session.subjects.return_value = (make_subject("Kiwi", "t9"),)
        with self.assertRaisesRegex(CogmoteConfigError, "Kiwi is not a subject"):
            write_back.configs(session)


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
