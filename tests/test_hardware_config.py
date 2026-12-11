import json
import os
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from mxbiflow.cogsoma.config.cogmote_config import CogmoteConfigError
from mxbiflow.cogsoma.config.hardware_config import (
    cogmote_device_name,
    cogmote_hardware_config,
)
from mxbiflow.core.path import get_mxbi_config_path, set_base_path
from mxbiflow.infra.hardware_config import HardwareConfigError, local_hardware_config

PRESET = {
    "screen_size": [1280, 800],
    "rewarders": [{"type": "rpi_gpio", "id": 0, "enabled": True, "pin": 13}],
    "detectors": [{"type": "mock", "id": 0, "enabled": True}],
}


class CogmoteHardwareConfigTests(unittest.TestCase):
    def test_the_preset_is_the_configuration(self) -> None:
        config = cogmote_hardware_config({"hardware": PRESET})

        self.assertEqual(config.screen_size, (1280, 800))
        self.assertEqual(config.rewarders[0].model_dump()["pin"], 13)

    def test_no_preset_is_an_error(self) -> None:
        for config in ({}, {"hardware": None}):
            with self.assertRaisesRegex(HardwareConfigError, "no hardware preset"):
                cogmote_hardware_config(config)

    def test_invalid_preset_is_an_error(self) -> None:
        with self.assertRaisesRegex(HardwareConfigError, "invalid"):
            cogmote_hardware_config({"hardware": {"screen_size": "big"}})

    def test_device_name_comes_from_cogmote(self) -> None:
        self.assertEqual(
            cogmote_device_name({"device": {"code": "mxbi3", "name": "Rig 3"}}),
            "Rig 3",
        )

    def test_no_device_name_is_an_error(self) -> None:
        for config in ({}, {"device": {"code": "mxbi3"}}, {"device": {"name": ""}}):
            with self.assertRaisesRegex(CogmoteConfigError, "no name"):
                cogmote_device_name(config)


class LocalHardwareConfigTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        root = Path(directory.name)
        home = patch.dict(os.environ, {"HOME": str(root / "home")})
        home.start()
        self.addCleanup(home.stop)
        set_base_path(root / "experiment")

    def test_reads_the_experiment_file(self) -> None:
        path = get_mxbi_config_path()
        path.parent.mkdir(parents=True)
        path.write_text(json.dumps(PRESET), encoding="utf-8")

        self.assertEqual(local_hardware_config().screen_size, (1280, 800))

    def test_no_file_is_an_error(self) -> None:
        with self.assertRaisesRegex(HardwareConfigError, "MXBI panel"):
            local_hardware_config()


if __name__ == "__main__":
    unittest.main()
