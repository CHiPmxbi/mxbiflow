"""Find the installed eye-tracker plugins and build the configuration union from them."""

import operator
from collections.abc import Iterable, Mapping
from functools import reduce
from importlib.metadata import EntryPoint, entry_points
from typing import Annotated, Any

from pydantic import BeforeValidator, Field

from .eyetracker import Eyetracker
from .mock_eyetracker import MOCK_PLUGIN
from .plugin import ENTRY_POINT_GROUP, EyetrackerConfig, EyetrackerPlugin

type Plugins = Mapping[str, EyetrackerPlugin[Any]]


def discover_plugins(
    found: Iterable[EntryPoint] | None = None,
) -> dict[str, EyetrackerPlugin[Any]]:
    """Return the mock tracker and every installed plugin, by configuration ``type``.

    Raises
    ------
    TypeError
        An entry point does not load an :class:`EyetrackerPlugin`.
    ValueError
        Two plugins claim the same ``type``.
    """
    plugins: dict[str, EyetrackerPlugin[Any]] = {MOCK_PLUGIN.type: MOCK_PLUGIN}
    for entry_point in (
        entry_points(group=ENTRY_POINT_GROUP) if found is None else found
    ):
        plugin = entry_point.load()
        if not isinstance(plugin, EyetrackerPlugin):
            raise TypeError(
                f"Entry point {entry_point.name} = {entry_point.value} in {ENTRY_POINT_GROUP} "
                "is not an EyetrackerPlugin"
            )
        if plugin.type in plugins:
            raise ValueError(
                f"Eye tracker type {plugin.type!r} is provided twice "
                f"(again by {entry_point.name} = {entry_point.value})"
            )
        plugins[plugin.type] = plugin
    return plugins


def eyetracker_model(plugins: Plugins) -> Any:
    """The annotation of one eye tracker configuration: a union of the plugins' models.

    A ``type`` no plugin provides fails with a message that names it, instead of pydantic's
    list of the expected tags.
    """

    def known_type(value: Any) -> Any:
        if isinstance(value, Mapping) and value.get("type") not in plugins:
            raise ValueError(
                f"No installed eye tracker plugin provides type {value.get('type')!r} "
                f"(installed: {', '.join(sorted(plugins))}); install the package that provides it"
            )
        return value

    models = [plugin.model for plugin in plugins.values()]
    if len(models) == 1:
        return Annotated[models[0], BeforeValidator(known_type)]
    union = reduce(operator.or_, models)
    return Annotated[union, Field(discriminator="type"), BeforeValidator(known_type)]


def create_eyetracker(config: EyetrackerConfig, plugins: Plugins) -> Eyetracker:
    """Build the tracker of one configuration with the plugin of its ``type``."""
    return plugins[config.type].create(config)
