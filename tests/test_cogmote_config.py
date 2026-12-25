import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import Mock, patch
from uuid import UUID

from subjects import make_subject

from mxbiflow.cogsoma.cogmatrix.target import cogmatrix_target
from mxbiflow.cogsoma.dto.remote import CogMatrixConfig
from mxbiflow.cogsoma.errors import CogmoteConfigError
from mxbiflow.cogsoma.start import check_flags, read_request
from mxbiflow.cogsoma.subject_ids import subject_ids
from mxbiflow.core.config_store import InvalidConfigError
from mxbiflow.core.configuration import Configuration
from mxbiflow.core.hardware import (
    hardware_lock,
    hardware_path,
    read_hardware,
    save_hardware,
)
from mxbiflow.driver import MXBIModel
from mxbiflow.gameloop.detector_bridge import DetectorBridge
from mxbiflow.models.session_config import SessionConfig

MIRA = str(UUID(int=3))


class ConfigurationFileTests(unittest.TestCase):
    def setUp(self) -> None:
        home = self.enterContext(tempfile.TemporaryDirectory())
        self.enterContext(patch.dict(os.environ, HOME=home))
        self.path = Path(home) / "configuration.json"
        self.session = SessionConfig(
            enable_audio=True,
            subjects=(make_subject("Mira", "t1", id=UUID(MIRA)),),
            unknown_animal_as="Mira",
        )

    def test_split_file_round_trip(self) -> None:
        with self.assertRaises(InvalidConfigError):
            Configuration.read(self.path)
        config = Configuration(session=self.session, hardware=MXBIModel())
        config.write(self.path)
        self.assertEqual(
            json.loads(self.path.read_bytes()), self.session.model_dump(mode="json")
        )
        with self.assertRaisesRegex(InvalidConfigError, "missing hardware"):
            Configuration.read(self.path)
        save_hardware(config.hardware, None)
        self.assertEqual(Configuration.read(self.path), config)
        with self.assertRaises(InvalidConfigError):
            read_request(self.path)

    def test_single_use_context(self) -> None:
        for context in ({}, {"context": {"cogmatrix": {"experimentGrantId": MIRA}}}):
            self.path.write_text(
                json.dumps(
                    {"configuration": self.session.model_dump(mode="json"), **context}
                )
            )
            self.assertEqual(read_request(self.path).configuration, self.session)
            with self.assertRaises(InvalidConfigError):
                Configuration.read(self.path)
        with self.assertRaises(InvalidConfigError):
            check_flags(Path("a"), Path("b"))

    def test_old_or_malformed_envelopes_fail(self) -> None:
        for data in [
            {"experiment_config": {}, "cogsoma_config": {}},
            {"configuration": {}, "context": None},
            {"configuration": {"record_video": 1}},
            {"configuration": {"enable_audio": 1}},
            {"configuration": {}, "context": {"cogmatrix": {"url": "unexpected"}}},
        ]:
            self.path.write_text(json.dumps(data))
            with self.assertRaises(InvalidConfigError):
                read_request(self.path)

    def test_single_and_multiple_subject_edits_over_the_sdk(self) -> None:
        import httpx
        from pymotego import Run

        observed: list[bytes] = []

        def accept(request: httpx.Request) -> httpx.Response:
            observed.append(request.content)
            return httpx.Response(204)

        special = {
            "a.b": [[], {}, None, [9007199254740993]],
            "α β": {"n": 18446744073709551615},
        }
        for count in (1, 2):
            subjects = [
                {
                    "name": f"A{i}",
                    "rfid_tag": f"0{i}",
                    "id": str(UUID(int=i + 1)),
                    "config": {"stages": {"idle": special}},
                }
                for i in range(count)
            ]
            self.path.write_text(
                json.dumps(
                    {
                        "configuration": {
                            "unknown_animal_as": "A0",
                            "subjects": subjects,
                            "stage_configs": {"idle": special},
                        }
                    }
                )
            )
            edited = read_request(self.path).configuration.model_copy(
                update={"note": "edited"}
            )
            with Run(transport=httpx.MockTransport(accept)) as run:
                run.write_back(
                    configuration_id="trial",
                    revision="rev",
                    configuration=edited.model_dump_json(),
                )
            result = json.loads(observed[-1])["configuration"]
            self.assertEqual(result["note"], "edited")
            self.assertNotIn("context", result)
            self.assertEqual(result["stage_configs"]["idle"], special)
            for before, after in zip(subjects, result["subjects"], strict=True):
                for key in ("name", "rfid_tag", "id"):
                    self.assertEqual(before[key], after[key])
                self.assertEqual(after["config"]["stages"]["idle"], special)

    def test_unrepresentable_decimal_refuses_before_edit(self) -> None:
        self.path.write_text(
            '{"configuration":{"stage_configs":{"idle":{"value":0.12345678901234567890123}}}}'
        )
        with self.assertRaisesRegex(InvalidConfigError, "round-trip"):
            read_request(self.path)

    def test_precision_loss_does_not_change_local_or_hardware_files(self) -> None:
        data = '{"stage_configs":{"idle":{"x":1e999}}}'
        self.path.write_text(data)
        with self.assertRaisesRegex(InvalidConfigError, "round-trip"):
            Configuration.read(self.path)
        self.assertEqual(self.path.read_text(), data)
        save_hardware(MXBIModel(), None)
        original = '{"camera":{"capture_latency_ms":1.000000000000000001}}'
        hardware_path().write_text(original)
        with self.assertRaisesRegex(InvalidConfigError, "round-trip"):
            read_hardware()
        self.assertEqual(hardware_path().read_text(), original)

    def test_report_name_comes_from_project(self) -> None:
        from mxbiflow.cogsoma.cogmote.service import experiment_name

        (self.path.parent / "pyproject.toml").write_text(
            '[project]\nname = "trial-task"'
        )
        self.assertEqual(experiment_name(self.path.parent), "trial-task")

    def test_lock_and_exact_version(self) -> None:
        from hashlib import sha256

        version = save_hardware(MXBIModel(), None)
        self.assertEqual(version, sha256(hardware_path().read_bytes()).hexdigest())
        with self.assertRaisesRegex(InvalidConfigError, "changed"):
            save_hardware(MXBIModel(), None)
        with (
            hardware_lock(),
            hardware_lock(),
            self.assertRaisesRegex(InvalidConfigError, "busy"),
        ):
            save_hardware(MXBIModel(), version)
        hardware_path().write_bytes(hardware_path().read_bytes() + b" ")
        with self.assertRaisesRegex(InvalidConfigError, "changed"):
            save_hardware(MXBIModel(), version)
        self.assertTrue(hardware_path().with_suffix(".json.lock").exists())
        hardware_path().write_text("[]")
        with self.assertRaises(InvalidConfigError):
            read_hardware(create=True)

    def test_grant_and_local_endpoint(self) -> None:
        with patch.dict(
            os.environ, COGMATRIX_ENDPOINT="https://matrix.example/api/graphql"
        ):
            with self.assertRaises(CogmoteConfigError):
                cogmatrix_target(None, subject_ids(self.session))
            target = cogmatrix_target(
                CogMatrixConfig(experimentGrantId=UUID(int=4)),
                subject_ids(self.session),
            )
            self.assertEqual(target.subject_ids, (UUID(MIRA),))
            self.assertEqual(target.experiment_grant_id, UUID(int=4))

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
