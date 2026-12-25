import json
import os
import tempfile
import time
import unittest
from pathlib import Path
from unittest.mock import patch

import numpy as np

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")


from mxbiflow.core.config_store import InvalidConfigError
from mxbiflow.core.configuration import Configuration
from mxbiflow.core.path import get_run_config_path, set_base_path
from mxbiflow.driver import MXBIModel, build_mxbi
from mxbiflow.driver.audioplayer import AudioPlayer, PlayStatus, PureToneUnit
from mxbiflow.ui.panel_source import LocalPanelSource

DEVICES = {
    "rewarders": [{"type": "mock", "enabled": True}],
    "detectors": [{"type": "mock", "enabled": True}],
}
PRESET = {**DEVICES, "frequency_response_table": {"1000": 60, "2000": 40}}
FILE_PATH = (
    "mxbiflow.driver.audioplayer.frequency_response_table."
    "frequency_response_table.FREQUENCY_RESPONSE_TABLE"
)


class PresetTableTests(unittest.TestCase):
    def setUp(self) -> None:
        directory = tempfile.TemporaryDirectory()
        self.addCleanup(directory.cleanup)
        self.root = Path(directory.name)
        home = patch.dict(os.environ, {"HOME": str(self.root / "home")})
        home.start()
        self.addCleanup(home.stop)
        set_base_path(self.root / "experiment")
        table_file = patch(FILE_PATH, self.root / "table.json")
        table_file.start()
        self.addCleanup(table_file.stop)

    @staticmethod
    def write(path: Path, config: object) -> None:
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(json.dumps(config), encoding="utf-8")

    def save_in_the_panel(self) -> dict[int, int]:
        """Save the hardware unchanged; return the table the run then has."""
        from mxbiflow.core.hardware import hardware_path

        self.write(hardware_path(), PRESET)
        self.write(get_run_config_path(), {})
        source = LocalPanelSource()
        source.save_hardware(source.hardware())
        saved = Configuration.read(get_run_config_path())
        return saved.hardware.frequency_response_table

    def test_the_configured_table_reaches_the_run(self) -> None:
        config = MXBIModel.model_validate(PRESET)
        table = build_mxbi(config).aplayer.frequency_response_table

        assert table is not None
        self.assertEqual(table.root, {1000: 60, 2000: 40})
        self.assertEqual(table.get_volume_by_freq(1000), 60)
        self.assertEqual(table.get_volume_by_freq(1900), 40)

    def test_the_panel_saves_the_table_of_the_file(self) -> None:
        self.write(self.root / "table.json", {"500": 10})

        self.assertEqual(self.save_in_the_panel(), {500: 10})

    def test_without_the_file_the_panel_keeps_the_table(self) -> None:
        self.assertEqual(self.save_in_the_panel(), {1000: 60, 2000: 40})

    def test_an_invalid_file_refuses_the_panel(self) -> None:
        self.write(self.root / "table.json", {"500": "loud"})

        with self.assertRaisesRegex(InvalidConfigError, "frequency response table"):
            LocalPanelSource()

    def test_a_volume_out_of_range_is_invalid(self) -> None:
        with self.assertRaises(ValueError):
            MXBIModel.model_validate({"frequency_response_table": {"1000": 101}})


class NoTableTests(unittest.TestCase):
    """What playback does without a table, and has to keep doing."""

    def test_an_empty_table_is_no_table(self) -> None:
        config = MXBIModel.model_validate(DEVICES)

        self.assertIsNone(build_mxbi(config).aplayer.frequency_response_table)

    def test_a_tone_plays_at_the_volume_of_its_unit(self) -> None:
        player = AudioPlayer()
        tone = np.full(4, 1000, dtype=np.int16)
        played: list[bytes] = []

        def play(_task: object, pcm: bytes, **_kwargs: object) -> PlayStatus:
            played.append(pcm)
            return PlayStatus.FINISHED

        unit = PureToneUnit(frequency_hz=1000, duration_ms=1, stimulus=tone)
        with patch.object(player, "_play_pcm_bytes_with_callback", play):
            task = player.play_puretone_sequence([unit])
            for _ in range(200):
                player.update()
                if task.done():
                    break
                time.sleep(0.01)

        self.assertTrue(task.done())
        self.assertEqual(played, [tone.tobytes()])


if __name__ == "__main__":
    unittest.main()
