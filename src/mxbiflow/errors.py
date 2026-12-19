"""Why a run does not start, or stops."""

from pydantic import ValidationError


class RunRefused(Exception):
    """The run refuses to start: its configuration or equipment cannot run it."""


class DeviceFailed(Exception):
    """A device of the rig stopped working during the run, which ends the run."""


def reasons(error: Exception) -> list[str]:
    """Why ``error`` refuses a configuration, one reason for each field it names.

    A reason is the field's path and pydantic's message.
    """
    if not isinstance(error, ValidationError):
        return [str(error)]
    return [
        " ".join((".".join(str(part) for part in detail["loc"]), detail["msg"])).strip()
        for detail in error.errors()
    ]
