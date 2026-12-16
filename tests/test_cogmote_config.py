import json
import tempfile
import unittest
from pathlib import Path
from typing import Any
from unittest.mock import Mock, patch
from uuid import UUID

from subjects import make_subject

from mxbiflow.cogsoma.config.cogmote_config import (
    CogmoteConfigError,
    cogmatrix_target,
    cogmote_section,
    subject_ids,
)
from mxbiflow.cogsoma.config.subject_configs import SubjectWriteBack
from mxbiflow.cogsoma.dto.cogmatrix import CogMatrixSession
from mxbiflow.cogsoma.run import CogmoteRun
from mxbiflow.core.config_store import InvalidConfigError
from mxbiflow.core.configuration import Configuration
from mxbiflow.gameloop.detector_bridge import DetectorBridge
from mxbiflow.models.session import SessionConfig

PROTOCOL, REPOSITORY, MIRA = (str(UUID(int=n)) for n in (1, 2, 3))
CONFIGURATION: dict[str, Any] = {
    "session": {
        "experimenter": "Ada",
        "protocol": {"id": PROTOCOL, "name": "P"},
        "repository": {"id": REPOSITORY, "name": "R"},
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
    "cogmote": {
        "configuration_id": "c1",
        "device_name": "Rig 3",
        "cogmatrix_url": "https://matrix.example/api/graphql",
        "operator": {"issuer": "https://id.example", "subject": "u1"},
    },
}


def changed(section: str, **changes: object) -> Configuration:
    """``CONFIGURATION`` with ``changes`` in one section."""
    return Configuration.model_validate(
        {**CONFIGURATION, section: {**CONFIGURATION[section], **changes}}
    )


class ConfigurationFileTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.path = Path(directory.name) / "config" / "run.json"

    def test_a_configuration_survives_the_file(self) -> None:
        configuration = Configuration.model_validate(CONFIGURATION)

        configuration.write(self.path)

        self.assertEqual(Configuration.read(self.path), configuration)

    def test_a_missing_file_is_refused(self) -> None:
        with self.assertRaisesRegex(InvalidConfigError, "cannot read.*run.json"):
            Configuration.read(self.path)

    def test_an_invalid_file_is_refused(self) -> None:
        self.path.parent.mkdir()
        session = CONFIGURATION["session"]
        for data, reason in (
            ([], "should be an object"),
            ({"session": session}, "hardware"),
            ({**CONFIGURATION, "revision": "r1"}, "revision"),
            ({**CONFIGURATION, "session": {**session, "notes": ""}}, "notes"),
            (
                {
                    **CONFIGURATION,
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
                Configuration.read(self.path)


class CogmoteRunTests(unittest.TestCase):
    def run_from(
        self, configuration: Configuration, *, recorded: bool = True
    ) -> CogmoteRun:
        return CogmoteRun(
            configuration,
            cogmatrix=Mock(),
            cogmatrix_session=CogMatrixSession() if recorded else None,
        )

    def test_the_run_plays_the_configuration_as_it_is(self) -> None:
        configuration = Configuration.model_validate(CONFIGURATION)

        config = self.run_from(configuration).config

        self.assertIs(config.session, configuration.session)
        self.assertIs(config.hardware, configuration.hardware)
        self.assertEqual(config.device_name, "Rig 3")

    def test_an_invalid_cogmote_section_is_refused(self) -> None:
        for changes, reason in (
            ({"configuration_id": ""}, "configuration_id"),
            ({"device_name": None}, "device_name"),
            ({"revision": "r1"}, "revision"),
        ):
            with (
                self.subTest(reason),
                self.assertRaisesRegex(CogmoteConfigError, f"(?s)invalid.*{reason}"),
            ):
                self.run_from(changed("cogmote", **changes))

    def test_a_run_to_record_needs_its_cogmatrix_records(self) -> None:
        for configuration, reason in (
            (changed("session", protocol=None), "choose a protocol"),
            (changed("session", repository={"name": "R"}), "choose a repository"),
            (changed("session", protocol={"id": "p1"}), "'p1' is not a UUID"),
            (changed("cogmote", operator=None), "cogmatrix_url and operator"),
            (changed("cogmote", cogmatrix_url=None), "cogmatrix_url and operator"),
        ):
            with self.subTest(reason):
                with self.assertRaisesRegex(CogmoteConfigError, reason):
                    self.run_from(configuration)
                # An experiment that records nothing runs without them.
                self.run_from(configuration, recorded=False)

    def test_every_subject_needs_its_id_to_be_written_back(self) -> None:
        with self.assertRaisesRegex(CogmoteConfigError, "no CogMatrix ID for Kiwi"):
            subject_ids(
                SessionConfig(
                    subjects=(
                        make_subject("Mira", "t1", id="a1"),
                        make_subject("Kiwi", "t2"),
                    ),
                    unknown_animal_as="Mira",
                )
            )
        with self.assertRaisesRegex(CogmoteConfigError, "no subjects"):
            subject_ids(SessionConfig())

    def test_the_target_is_what_the_run_is_recorded_with(self) -> None:
        configuration = Configuration.model_validate(CONFIGURATION)

        target = cogmatrix_target(configuration.session, cogmote_section(configuration))

        self.assertEqual(target.subject_ids, (UUID(MIRA),))
        self.assertEqual(str(target.protocol_id), PROTOCOL)
        self.assertEqual(str(target.repository_id), REPOSITORY)


class SubjectWriteBackTests(unittest.TestCase):
    def test_sends_each_animals_configuration_by_subject_id(self) -> None:
        write_back = SubjectWriteBack(configuration_id="c1", subject_ids={"Mira": "a1"})
        own = {"detect": {"reward_ms": 5}}
        session = Mock()
        session.subjects.return_value = (
            make_subject("Mira", "t1", stage="detect", level=3, stages=own),
        )

        configs = write_back.configs(session)
        self.assertEqual(
            configs, {"a1": {"stage": "detect", "level": 3, "stages": own}}
        )
        with patch("mxbiflow.cogsoma.config.subject_configs.Client") as client:
            write_back.send(configs)
        put = client.return_value.__enter__.return_value.write_back_subjects
        [(configuration, written)] = [call.args for call in put.call_args_list]
        self.assertEqual(configuration, "c1")
        self.assertEqual(written["a1"].stages, own)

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
