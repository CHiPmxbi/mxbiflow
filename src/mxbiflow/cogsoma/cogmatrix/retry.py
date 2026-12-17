"""Try a request to CogMatrix again when the cause may pass."""

from collections.abc import Callable

import httpx
import stamina
from cogmatrix import HTTPError, StorageError, TransportError
from cogmatrix.auth import AuthenticationError
from cogmatrix.transfer import UploadInterrupted

from ...utils.logger import logger

ATTEMPTS = 4
"""How often a request is tried: it waits 5, 15 and 45 seconds in between."""


def retry[T](
    request: Callable[[], T],
    attempts: int = ATTEMPTS,
    *,
    on: Callable[[Exception], bool] | None = None,
) -> T:
    for attempt in stamina.retry_context(
        on=on or may_pass,
        attempts=attempts,
        timeout=None,
        wait_initial=5,
        wait_exp_base=3,
        wait_max=45,
        wait_jitter=0,
    ):
        with attempt:
            if attempt.num > 1:
                logger.info("trying CogMatrix again, %d of %d", attempt.num, attempts)
            return request()
    raise AssertionError("stamina raises the last error")


def may_pass(error: Exception) -> bool:
    """The same request may succeed a little later: the network or a server failed.

    A presigned storage URL that expired and a token cogmoteGO cannot fetch now count
    too. What CogMatrix refused, such as an unknown device or a file it has with other
    content, stays refused.
    """
    if isinstance(error, UploadInterrupted) and isinstance(error.__cause__, Exception):
        return may_pass(error.__cause__)
    if isinstance(error, HTTPError):
        return error.status_code >= 500
    return isinstance(
        error,
        (TransportError, StorageError, AuthenticationError, httpx.TransportError),
    )


def not_sent(error: Exception) -> bool:
    """CogMatrix never saw the request, so sending it again cannot do it twice.

    Creating a session needs this: one whose answer was lost exists already.
    """
    return isinstance(error, AuthenticationError) or isinstance(
        error.__cause__, (httpx.ConnectError, httpx.ConnectTimeout)
    )
