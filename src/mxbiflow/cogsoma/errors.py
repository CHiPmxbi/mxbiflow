from ..errors import RunRefused


class CogmoteConfigError(RunRefused):
    """The cogmote configuration cannot start a run; the message says why."""
