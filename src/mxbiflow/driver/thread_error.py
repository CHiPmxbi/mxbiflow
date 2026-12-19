"""Carries an error from a device's thread to the game loop."""

from collections.abc import Iterator
from contextlib import contextmanager

from ..errors import DeviceFailed
from ..utils.logger import logger


class ThreadError:
    """What went wrong in the threads of ``device``, the name people read.

    The thread does its work in ``with caught():``; the game loop calls ``check``.
    """

    def __init__(self, device: str) -> None:
        self._device = device
        self._error: Exception | None = None

    @contextmanager
    def caught(self) -> Iterator[None]:
        """Log and keep an error of the block, which ends there."""
        try:
            yield
        except Exception as error:  # noqa: BLE001 - raised again by check
            logger.exception("%s failed", self._device)
            self._error = error

    def check(self) -> None:
        """Raise ``DeviceFailed`` once a block has failed."""
        if self._error is not None:
            raise DeviceFailed(f"{self._device} failed: {self._error}") from self._error
