"""``db.json`` as the rig's copy of the animals in CogMatrix.

The database is where animals come from. A run started without it, such as on a test
machine offline, takes them from ``db.json``, which is updated whenever the rig sees
them: from the configuration of a run from cogmote, and from CogMatrix's subjects
while an operator is signed in at the rig.
"""

from collections.abc import Mapping

from ...core.config_store import ConfigStore, InvalidConfigError
from ...core.path import get_database_path
from ...models.database import MXBIDatabase
from ...utils.logger import logger


def update_local_database(
    *, animals: Mapping[str, str], experimenter: str = ""
) -> None:
    """Add ``animals``, RFID tags by name, and ``experimenter`` to ``db.json``.

    An animal replaces those with its name or its tag; all others stay. A file that
    cannot be read or written is logged and left alone, because nothing but a later
    local run needs it.
    """
    try:
        store = ConfigStore(get_database_path(), MXBIDatabase)
        old = store.value
        kept = {tag: name for tag, name in old.animals.items() if name not in animals}
        experimenters = old.experimenter
        if experimenter and experimenter not in experimenters:
            experimenters = [*experimenters, experimenter]
        new = MXBIDatabase(
            experimenter=experimenters,
            animals=kept | {tag: name for name, tag in animals.items()},
        )
        if new != old:
            store.save(new)
    except (InvalidConfigError, OSError, RuntimeError) as error:
        logger.error("cannot update the local animals: %s", error)
