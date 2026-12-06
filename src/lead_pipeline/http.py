"""HTTP client shared by every source and by the HubSpot sync.

Handles the three things that make API calls fail in practice: temporary
errors (retry with backoff), rate limits (wait as long as the server asks),
and calling too fast in the first place (minimum gap between requests).
"""
import logging
import random
import time
from collections.abc import Callable

import httpx
from tenacity import Retrying, retry_if_exception_type, stop_after_attempt

log = logging.getLogger(__name__)

RETRY_STATUSES = {429, 500, 502, 503, 504}
MAX_WAIT_SECONDS = 60.0


class ApiError(Exception):
    """The server rejected the request and retrying will not help."""

    def __init__(self, status_code: int, body: str):
        super().__init__(f"HTTP {status_code}: {body[:300]}")
        self.status_code = status_code
        self.body = body


class RateLimitExceeded(Exception):
    """The rate limit resets too far in the future to wait for."""


class _Retryable(Exception):
    def __init__(self, reason: str, retry_after: float | None = None):
        super().__init__(reason)
        self.retry_after = retry_after


def _wait(retry_state) -> float:
    exc = retry_state.outcome.exception()
    if isinstance(exc, _Retryable) and exc.retry_after is not None:
        return exc.retry_after
    backoff = min(2.0 ** (retry_state.attempt_number - 1), MAX_WAIT_SECONDS)
    return backoff + random.uniform(0, 0.5)


def _rate_limit_wait(response: httpx.Response) -> float | None:
    """Seconds the server asks us to wait, or None if this is not a rate limit."""
    retry_after = response.headers.get("retry-after")
    if retry_after and retry_after.isdigit():
        return float(retry_after)
    # GitHub signals an exhausted quota with 403 and these headers.
    if response.headers.get("x-ratelimit-remaining") == "0":
        reset = response.headers.get("x-ratelimit-reset")
        if reset and reset.isdigit():
            return max(float(reset) - time.time(), 0) + 1
    return 0.0 if response.status_code == 429 else None


class ApiClient:
    def __init__(
        self,
        base_url: str,
        headers: dict[str, str] | None = None,
        min_interval: float = 0.0,
        max_attempts: int = 5,
        timeout: float = 20.0,
        transport: httpx.BaseTransport | None = None,
        sleep: Callable[[float], None] = time.sleep,
    ):
        self._client = httpx.Client(
            base_url=base_url, headers=headers, timeout=timeout, transport=transport
        )
        self._min_interval = min_interval
        self._max_attempts = max_attempts
        self._sleep = sleep
        self._last_request = 0.0

    def _throttle(self) -> None:
        gap = self._min_interval - (time.monotonic() - self._last_request)
        if gap > 0:
            self._sleep(gap)
        self._last_request = time.monotonic()

    def _send(self, method: str, url: str, **kwargs) -> httpx.Response:
        self._throttle()
        try:
            response = self._client.request(method, url, **kwargs)
        except httpx.TransportError as exc:
            raise _Retryable(f"{type(exc).__name__}: {exc}") from exc

        if response.is_success:
            return response

        wait = _rate_limit_wait(response)
        if wait is not None:
            if wait > MAX_WAIT_SECONDS:
                raise RateLimitExceeded(f"{url}: rate limit resets in {wait:.0f}s")
            raise _Retryable(f"rate limited on {url}", retry_after=wait or None)
        if response.status_code in RETRY_STATUSES:
            raise _Retryable(f"HTTP {response.status_code} on {url}")
        raise ApiError(response.status_code, response.text)

    def request(self, method: str, url: str, **kwargs) -> httpx.Response:
        retrying = Retrying(
            retry=retry_if_exception_type(_Retryable),
            stop=stop_after_attempt(self._max_attempts),
            wait=_wait,
            sleep=self._sleep,
            before_sleep=lambda rs: log.warning(
                "retrying after attempt %d: %s", rs.attempt_number, rs.outcome.exception()
            ),
            reraise=True,
        )
        try:
            return retrying(self._send, method, url, **kwargs)
        except _Retryable as exc:
            raise ApiError(0, f"gave up after {self._max_attempts} attempts: {exc}") from exc

    def get(self, url: str, **kwargs) -> httpx.Response:
        return self.request("GET", url, **kwargs)

    def post(self, url: str, **kwargs) -> httpx.Response:
        return self.request("POST", url, **kwargs)

    def patch(self, url: str, **kwargs) -> httpx.Response:
        return self.request("PATCH", url, **kwargs)
