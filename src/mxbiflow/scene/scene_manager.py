from pygame import Event, Surface

from ..models.levels import Levels
from ..models.stage_config import DEFAULT_KEY, StageConfig
from .idle.idle import IDLE
from .scene import Scene


class SceneManager:
    _scenes: dict[str, type[Scene]]

    def __init__(self) -> None:
        self._scenes = {}

        self.current: Scene | None = None
        self._pending: Scene | None = None
        self._default_scene: type[Scene] = IDLE
        self._fault_fallback: type[Scene] | None = None

        self.register([IDLE])

    def register(self, scene: dict[str, type[Scene]] | list[type[Scene]]) -> None:
        """Add the experiment's stages.

        Raises ``TypeError`` for one that has only half of what levels need.
        """
        named = scene if isinstance(scene, dict) else {s.name(): s for s in scene}
        for s in named.values():
            _check_levels(s)
        self._scenes.update(named)

    @property
    def scenes(self) -> dict[str, type[Scene]]:
        return self._scenes

    @property
    def stage_level_tables(self) -> dict[str, dict[str, list[int]]]:
        return {
            name: {DEFAULT_KEY: scene.level_ids()}
            for name, scene in self._scenes.items()
        }

    @property
    def default_scene(self) -> type[Scene]:
        return self._default_scene

    @default_scene.setter
    def default_scene(self, name: str) -> None:
        self._default_scene = self._scenes[name]

    @property
    def fault_fallback(self) -> type[Scene] | None:
        """The scene after a failure; ``None`` is a black screen."""
        return self._fault_fallback

    @fault_fallback.setter
    def fault_fallback(self, name: str) -> None:
        self._fault_fallback = self._scenes[name]

    def switch(self, scene: Scene, defer: bool = True) -> None:
        """Make ``scene`` the current one, after this frame if ``defer``."""
        if defer:
            self._pending = scene
        else:
            self._switch(scene)

    def _switch(self, next_scene: Scene) -> None:
        prev = self.current
        if prev is not None and prev.running:
            prev.quit()

        self.current = next_scene
        next_scene.start()

    def apply_pending(self) -> bool:
        if self._pending is None:
            return False
        next_scene = self._pending
        self._pending = None
        self._switch(next_scene)
        return True

    def handle_event(self, event: Event) -> None:
        if self.current:
            self.current.handle_event(event)

    def update(self, dt_s: float) -> None:
        if self.current:
            self.current.update(dt_s)

    def draw(self, screen: Surface) -> None:
        if self.current:
            self.current.draw(screen)


def _check_levels(scene: type[Scene]) -> None:
    model = scene.config_model
    has_table = model is not None and issubclass(model, StageConfig)
    if has_table != (scene.progress is Levels):
        raise TypeError(
            f"{scene.__name__}: a stage with levels needs both `progress = Levels` and "
            "a StageConfig as its config_model"
        )
