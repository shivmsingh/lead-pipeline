import time

import httpx
import pytest

from lead_pipeline.http import ApiClient, ApiError, RateLimitExceeded


def make_client(responses, **kwargs):
    """A client whose server replies with `responses` in order, and that records its sleeps."""
    calls, sleeps = [], []
    queue = iter(responses)

    def handler(request):
        calls.append(request)
        reply = next(queue)
        if isinstance(reply, Exception):
            raise reply
        return reply

    client = ApiClient("https://api.test", transport=httpx.MockTransport(handler),
                       sleep=sleeps.append, **kwargs)
    return client, calls, sleeps


def test_retries_server_errors_then_succeeds():
    client, calls, sleeps = make_client([httpx.Response(503), httpx.Response(500),
                                         httpx.Response(200, json={"ok": True})])
    assert client.get("/x").json() == {"ok": True}
    assert len(calls) == 3
    assert len(sleeps) == 2 and sleeps[1] > sleeps[0]  # backoff grows


def test_retries_network_errors():
    client, calls, _ = make_client([httpx.ConnectError("down"), httpx.Response(200)])
    assert client.get("/x").status_code == 200
    assert len(calls) == 2


def test_waits_as_long_as_retry_after_says():
    client, _, sleeps = make_client([httpx.Response(429, headers={"Retry-After": "7"}),
                                     httpx.Response(200)])
    client.get("/x")
    assert sleeps == [7.0]


def test_gives_up_after_max_attempts():
    client, calls, _ = make_client([httpx.Response(500)] * 3, max_attempts=3)
    with pytest.raises(ApiError, match="gave up after 3 attempts"):
        client.get("/x")
    assert len(calls) == 3


def test_client_errors_are_not_retried():
    client, calls, _ = make_client([httpx.Response(404, text="nope")])
    with pytest.raises(ApiError) as exc:
        client.get("/x")
    assert exc.value.status_code == 404
    assert len(calls) == 1


def test_far_off_rate_limit_reset_stops_instead_of_sleeping():
    headers = {"x-ratelimit-remaining": "0", "x-ratelimit-reset": str(int(time.time()) + 3000)}
    client, calls, sleeps = make_client([httpx.Response(403, headers=headers)])
    with pytest.raises(RateLimitExceeded):
        client.get("/x")
    assert len(calls) == 1 and sleeps == []


def test_keeps_minimum_gap_between_requests():
    client, _, sleeps = make_client([httpx.Response(200), httpx.Response(200)], min_interval=5)
    client.get("/x")
    client.get("/x")
    assert len(sleeps) == 1 and 4 < sleeps[0] <= 5
