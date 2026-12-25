import unittest
from unittest.mock import patch

import numpy as np

from mxbiflow.driver.audioplayer import AudioPlayer, PreparedSound, Sound
from mxbiflow.stimuli import PureToneGenerator, PureToneUnit, tone_train


class ToneTests(unittest.TestCase):
    def test_build_offline_then_prepare_for_a_different_device(self) -> None:
        with (
            patch("sounddevice.query_devices") as query,
            patch("sounddevice.OutputStream") as stream,
        ):
            generator = PureToneGenerator(sample_rate=48000)
            units = generator.generate_stimulus_sequence(
                [PureToneUnit(1000, 20), PureToneUnit(0, 20)], 80
            )
            sound = tone_train(units, sample_rate_hz=generator.sample_rate)
            self.assertIsInstance(sound, Sound)
            self.assertEqual(sound.samples.shape, (3840, 1))
            self.assertTrue(np.any(sound.samples[:960]))
            self.assertFalse(np.any(sound.samples[960:1920]))
            query.assert_not_called()
            stream.assert_not_called()

            player = AudioPlayer(sample_rate_hz=24000, channels=2)
            self.addCleanup(player.close)
            stimulus = player.prepare(sound)
            self.assertIsInstance(stimulus, PreparedSound)
            self.assertEqual(stimulus.sound.samples.shape, (1920, 2))
            self.assertEqual(stimulus.sound.duration_ms, sound.duration_ms)
            player.play(stimulus)
            stream.assert_called_once()
