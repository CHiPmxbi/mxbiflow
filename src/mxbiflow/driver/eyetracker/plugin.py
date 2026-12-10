"""Eye-tracker plugins: packages that add a tracker backend through an entry point.

A plugin package exposes one :class:`EyetrackerPlugin` in the ``mxbiflow.eyetrackers``
entry point group, for example in its ``pyproject.toml``::

    [project.entry-points."mxbiflow.eyetrackers"]
    mx_eye = "mxbiflow_mx_eye:PLUGIN"

mxbiflow keeps the interface and the mock tracker; real backends and their SDKs live in the
plugin packages, so experiments without a tracker never install them.
"""

from collections.abc import Callable
from dataclasses import dataclass

from pydantic import BaseModel, Field

from .eyetracker import Eyetracker

ENTRY_POINT_GROUP = "mxbiflow.eyetrackers"


class EyetrackerConfig(BaseModel):
    """Fields every eye tracker's configuration has.

    A plugin's model subclasses it and narrows ``type`` to a ``Literal`` with a default, which is
    the name the hardware configuration uses for that backend.
    """

    type: str
    id: int = Field(default=0, ge=0)
    enabled: bool = False

    @property
    def device_type(self) -> str:
        return self.type


@dataclass(frozen=True, slots=True)
class EyetrackerPlugin[C: EyetrackerConfig]:
    """One eye tracker backend: its configuration model and how to build it from one."""

    model: type[C]
    create: Callable[[C], Eyetracker]

    @property
    def type(self) -> str:
        """The ``type`` value of the backend's configurations."""
        default = self.model.model_fields["type"].default
        if not isinstance(default, str) or not default:
            raise TypeError(
                f"{self.model.__qualname__}.type needs a Literal string default naming the backend"
            )
        return default
