"""Levels, the progress of a stage that gets harder step by step.

A stage uses them with ``progress = Levels`` and a
:class:`~mxbiflow.models.stage_config.StageConfig`, whose level table has the parameters
of each level.
"""

from pydantic import BaseModel, Field, PrivateAttr


class Levels(BaseModel):
    """An animal's level in a stage, from 1 on."""

    level: int = Field(default=1, ge=1, title="Level")

    _trial_id: int = PrivateAttr(default=0)

    @property
    def trial_id(self) -> int:
        """The trials the animal started at this level in this run."""
        return self._trial_id

    def add_trial(self) -> None:
        self._trial_id += 1

    def level_up(self, *, last_level: int) -> bool:
        """Move one level up; ``False`` when the animal is at ``last_level`` already."""
        if self.level >= last_level:
            return False
        self._move_to(self.level + 1)
        return True

    def level_down(self) -> bool:
        """Move one level down; ``False`` when the animal is at level 1 already."""
        if self.level == 1:
            return False
        self._move_to(self.level - 1)
        return True

    def _move_to(self, level: int) -> None:
        self.level = level
        self._trial_id = 0
