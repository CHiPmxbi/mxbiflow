import unittest

from mxbiflow.assets import CLICKER_PATH
from mxbiflow.driver.audioplayer import Sound


class ClickerTest(unittest.TestCase):
    def test_bundled_clicker_loads(self) -> None:
        loaded = Sound.load(CLICKER_PATH)

        self.assertEqual(str(loaded.samples.dtype), "float32")
        self.assertEqual(loaded.channels, 2)
        self.assertEqual(loaded.sample_rate_hz, 44100)
        self.assertEqual(loaded.frames, 22050)


if __name__ == "__main__":
    unittest.main()
