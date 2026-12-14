"""Errors shared by the run's sources (#309)."""


class RunRefused(Exception):
    """The run refuses to start: its configuration or equipment cannot run it.

    :func:`~mxbiflow.run.run_experiment` hands it to the run's source
    (:meth:`~mxbiflow.bootstrap.Run.refused`) and exits with status 1.
    """
