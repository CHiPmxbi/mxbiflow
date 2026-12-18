import unittest
from unittest.mock import Mock

from pydantic import BaseModel
from test_session import make_session

from mxbiflow.cogsoma.camera.service import trial_caption
from mxbiflow.core.context import MXBIFlow
from mxbiflow.infra.post_processing import summarize
from mxbiflow.models import AnimalBaseInfo


class Result(BaseModel):
    animal: AnimalBaseInfo


class Plain(BaseModel):
    trial: int


class PublishTrialMarkTests(unittest.TestCase):
    def setUp(self) -> None:
        self.session = make_session()
        self.session.set_current_animal("animal-1")
        self.mxbiflow = MXBIFlow(self.session, Mock())
        self.session.add_trial()

    def level_up_trial(self) -> None:
        """Publish as a stage does: the base info is from the trial's start."""
        animal = self.session.require_current_animal()
        result = Result(animal=animal.base_info)
        animal.current_stage.require_levels().level_up(last_level=3)
        self.mxbiflow.publish_trial(result, correct=True)

    def test_a_level_up_trial_keeps_the_level_it_started_with(self) -> None:
        self.level_up_trial()

        mark = self.mxbiflow.trials[0]
        self.assertEqual(mark.stage, "vocalization_discriminate")
        self.assertEqual(mark.level, 2)
        self.assertEqual(mark.trial_id, 1)

    def test_the_caption_shows_the_starting_level(self) -> None:
        self.level_up_trial()

        self.assertEqual(
            trial_caption(self.mxbiflow.trials[0]).text,
            "trial 1 | animal-1 | vocalization_discriminate@2 | correct",
        )

    def test_the_run_summary_counts_the_trial_and_the_level_change(self) -> None:
        self.level_up_trial()

        animal = summarize(self.session, self.mxbiflow.trials).animals[0]

        self.assertEqual(animal.trials, 1)
        self.assertEqual(animal.accuracy, 1.0)
        self.assertEqual(animal.stages[0].initial_level, 2)
        self.assertEqual(animal.stages[0].final_level, 3)

    def test_a_record_without_base_info_uses_the_session(self) -> None:
        for record in ({"trial": 1}, Plain(trial=1)):
            with self.subTest(record=type(record).__name__):
                mxbiflow = MXBIFlow(self.session, Mock())

                mxbiflow.publish_trial(record, correct=None)

                mark = mxbiflow.trials[0]
                self.assertEqual(mark.level, 2)
                self.assertEqual(mark.trial_id, 1)
                self.assertEqual(mark.stage, "vocalization_discriminate")

    def test_a_stage_without_levels_has_none(self) -> None:
        self.session.set_current_stage("idle")
        self.session.add_trial()
        animal = self.session.require_current_animal()

        self.mxbiflow.publish_trial(Result(animal=animal.base_info), correct=None)

        self.assertIsNone(animal.base_info.level)
        self.assertIsNone(animal.base_info.level_trial_id)
        self.assertEqual(
            trial_caption(self.mxbiflow.trials[0]).text,
            "trial 2 | animal-1 | idle | -",
        )
        stage = summarize(self.session, self.mxbiflow.trials).animals[0].stages[1]
        self.assertEqual((stage.initial_level, stage.final_level), (None, None))


if __name__ == "__main__":
    unittest.main()
