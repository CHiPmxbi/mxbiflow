"""Errors shared by the run's sources (#309)."""

from pydantic import ValidationError


class RunRefused(Exception):
    """The run refuses to start: its configuration or equipment cannot run it.

    :func:`~mxbiflow.run.run_experiment` hands it to the run's source
    (:meth:`~mxbiflow.bootstrap.Run.refused`) and exits with status 1.
    """


def reasons(error: Exception) -> list[str]:
    """Why ``error`` refuses a configuration, one reason for each field it names.

    Pydantic's message and the field's path; its own text adds the input and a link,
    too long for the operators who read why a run does not start.
    """
    if not isinstance(error, ValidationError):
        return [str(error)]
    return [
        " ".join((".".join(str(part) for part in detail["loc"]), detail["msg"])).strip()
        for detail in error.errors()
    ]
