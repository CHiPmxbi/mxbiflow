import unittest

from pydantic import ValidationError

from mxbiflow.models.animal import StageState
from mxbiflow.models.levels import Levels


class LevelsTests(unittest.TestCase):
    def test_levels_stop_at_the_first_and_the_last(self) -> None:
        levels = Levels()

        self.assertFalse(levels.level_down())
        self.assertTrue(levels.level_up(last_level=2))
        self.assertFalse(levels.level_up(last_level=2))
        self.assertEqual(levels.level, 2)
        self.assertTrue(levels.level_down())
        self.assertEqual(levels.level, 1)

    def test_only_a_level_change_starts_the_trials_again(self) -> None:
        levels = Levels(level=2)
        levels.add_trial()

        levels.level_up(last_level=2)
        self.assertEqual(levels.trial_id, 1)
        levels.level_down()
        self.assertEqual(levels.trial_id, 0)

    def test_only_the_level_is_saved(self) -> None:
        levels = Levels(level=2)
        levels.add_trial()

        self.assertEqual(levels.model_dump(), {"level": 2})
        with self.assertRaises(ValidationError):
            Levels(level=0)

    def test_a_stage_without_levels_says_so(self) -> None:
        with self.assertRaisesRegex(ValueError, "stage idle has no levels"):
            StageState(stage_name="idle").require_levels()


if __name__ == "__main__":
    unittest.main()
