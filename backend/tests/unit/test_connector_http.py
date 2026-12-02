"""Shared HTTP client for connectors (DESIGN §8.2): timeouts, retries, Retry-After,
rate limit, credentials kept out of errors. Recorded responses only (respx)."""

from __future__ import annotations

import httpx
import pytest
import respx

from lumen.connectors.common import (
    ConnectorHttp,
    ConnectorHttpError,
    HttpOptions,
    PrivateNetworkError,
    validate_public_url,
)

BASE = "https://wiki.example.com"


class FakeClock:
    """Replaces sleeping and the clock, so no test waits for real."""

    def __init__(self) -> None:
        self.now = 0.0
        self.sleeps: list[float] = []

    async def sleep(self, seconds: float) -> None:
        self.sleeps.append(seconds)
        self.now += seconds

    def monotonic(self) -> float:
        return self.now


def client(clock: FakeClock, **options: float | int | None) -> ConnectorHttp:
    return ConnectorHttp(
        base_url=BASE,
        headers={"Authorization": "Bearer s3cr3t-token-value"},
        secrets=["s3cr3t-token-value", "hunter2-password"],
        options=HttpOptions(**options),  # type: ignore[arg-type]
        sleep=clock.sleep,
        monotonic=clock.monotonic,
    )


@respx.mock
async def test_server_errors_are_retried_with_backoff() -> None:
    clock = FakeClock()
    route = respx.get(f"{BASE}/page").mock(
        side_effect=[httpx.Response(503), httpx.Response(502), httpx.Response(200, json={})]
    )
    async with client(clock, backoff_seconds=1.0) as http:
        response = await http.get("/page")
    assert response.status_code == 200
    assert route.call_count == 3
    assert clock.sleeps == [1.0, 2.0]


@respx.mock
async def test_retry_after_is_respected() -> None:
    clock = FakeClock()
    respx.get(f"{BASE}/page").mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "7"}), httpx.Response(200)]
    )
    async with client(clock) as http:
        await http.get("/page")
    assert clock.sleeps == [7.0]


@respx.mock
async def test_retry_after_as_a_date_is_respected() -> None:
    clock = FakeClock()
    respx.get(f"{BASE}/page").mock(
        side_effect=[
            httpx.Response(503, headers={"Retry-After": "Wed, 21 Oct 2015 07:28:00 GMT"}),
            httpx.Response(200),
        ]
    )
    async with client(clock, backoff_seconds=3.0) as http:
        await http.get("/page")
    assert clock.sleeps == [0.0]  # a date in the past: retry at once


@respx.mock
async def test_a_very_long_retry_after_is_capped() -> None:
    clock = FakeClock()
    respx.get(f"{BASE}/page").mock(
        side_effect=[httpx.Response(429, headers={"Retry-After": "86400"}), httpx.Response(200)]
    )
    async with client(clock, max_wait_seconds=120.0) as http:
        await http.get("/page")
    assert clock.sleeps == [120.0]


@respx.mock
async def test_gives_up_after_the_last_attempt() -> None:
    clock = FakeClock()
    route = respx.get(f"{BASE}/page").mock(return_value=httpx.Response(503))
    async with client(clock, max_attempts=3) as http:
        with pytest.raises(ConnectorHttpError) as caught:
            await http.get("/page")
    assert route.call_count == 3
    assert caught.value.status_code == 503
    assert "after 3 attempts" in str(caught.value)


@respx.mock
async def test_client_errors_are_not_retried() -> None:
    clock = FakeClock()
    route = respx.get(f"{BASE}/page").mock(return_value=httpx.Response(404))
    async with client(clock) as http:
        with pytest.raises(ConnectorHttpError) as caught:
            await http.get("/page")
    assert route.call_count == 1
    assert caught.value.status_code == 404


@respx.mock
async def test_timeouts_and_connection_errors_are_retried() -> None:
    clock = FakeClock()
    route = respx.get(f"{BASE}/page").mock(
        side_effect=[httpx.ConnectTimeout("slow"), httpx.ConnectError("down"), httpx.Response(200)]
    )
    async with client(clock) as http:
        assert (await http.get("/page")).status_code == 200
    assert route.call_count == 3


def test_requests_have_timeouts() -> None:
    http = ConnectorHttp(options=HttpOptions(timeout_seconds=12.0, connect_timeout_seconds=4.0))
    assert http.client.timeout.read == 12.0
    assert http.client.timeout.connect == 4.0


@respx.mock
async def test_rate_limit_spaces_out_requests() -> None:
    clock = FakeClock()
    respx.get(f"{BASE}/page").mock(return_value=httpx.Response(200))
    async with client(clock, requests_per_second=2.0) as http:
        for _ in range(3):
            await http.get("/page")
    assert clock.sleeps == [0.5, 0.5]


@respx.mock
async def test_credentials_never_appear_in_errors() -> None:
    clock = FakeClock()
    respx.get(f"{BASE}/page").mock(
        return_value=httpx.Response(401, text="token s3cr3t-token-value is wrong")
    )
    async with client(clock) as http:
        with pytest.raises(ConnectorHttpError) as caught:
            await http.get("/page?api_key=hunter2-password&space=FIN")
    message = str(caught.value)
    assert "s3cr3t-token-value" not in message
    assert "hunter2-password" not in message
    assert "api_key" not in message  # query strings are left out of errors
    assert "401" in message and "/page" in message
    assert caught.value.__cause__ is None  # httpx's own error (with the URL) is not attached


@respx.mock
async def test_connection_errors_hide_credentials_too() -> None:
    clock = FakeClock()
    respx.get(f"{BASE}/page").mock(side_effect=httpx.ConnectError("refused for hunter2-password"))
    async with client(clock, max_attempts=1) as http:
        with pytest.raises(ConnectorHttpError) as caught:
            await http.get("/page")
    assert "hunter2-password" not in str(caught.value)
    assert "ConnectError" in str(caught.value)


@pytest.mark.parametrize(
    "url",
    ["http://127.0.0.1/", "http://169.254.169.254/latest/meta-data/"],
)
async def test_private_ip_urls_are_refused_unless_explicitly_allowed(url: str) -> None:
    with pytest.raises(PrivateNetworkError):
        await validate_public_url(url)

    # This only validates the opt-in; it deliberately makes no network request.
    await validate_public_url(url, allow_private_network=True)


async def test_hostnames_resolving_to_private_ips_are_refused(
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    def private_addresses(*args: object, **kwargs: object) -> list[tuple[object, ...]]:
        return [
            (
                2,
                1,
                6,
                "",
                ("10.0.0.5", 80),
            )
        ]

    monkeypatch.setattr("lumen.connectors.common.socket.getaddrinfo", private_addresses)

    with pytest.raises(PrivateNetworkError):
        await validate_public_url("http://intranet.example/")


# POST and PATCH may already have done something when a server error comes back, so they
# are only sent again when that is known to be harmless.


@respx.mock
async def test_post_is_not_repeated_after_a_server_error() -> None:
    clock = FakeClock()
    route = respx.post(f"{BASE}/create").mock(return_value=httpx.Response(502))
    async with client(clock) as http:
        with pytest.raises(ConnectorHttpError) as caught:
            await http.post("/create", json={})
    assert route.call_count == 1
    assert caught.value.status_code == 502


@respx.mock
async def test_post_is_not_repeated_after_a_read_timeout() -> None:
    clock = FakeClock()
    route = respx.post(f"{BASE}/create").mock(side_effect=httpx.ReadTimeout("slow"))
    async with client(clock) as http:
        with pytest.raises(ConnectorHttpError, match="ReadTimeout"):
            await http.post("/create", json={})
    assert route.call_count == 1  # the server may have acted before it stopped answering


@respx.mock
async def test_post_is_repeated_when_the_server_cannot_have_acted() -> None:
    clock = FakeClock()
    route = respx.post(f"{BASE}/create").mock(
        side_effect=[
            httpx.ConnectError("down"),
            httpx.Response(429, headers={"Retry-After": "2"}),
            httpx.Response(201),
        ]
    )
    async with client(clock) as http:
        assert (await http.post("/create", json={})).status_code == 201
    assert route.call_count == 3


@respx.mock
async def test_a_post_that_only_reads_can_be_marked_repeatable() -> None:
    clock = FakeClock()
    route = respx.post(f"{BASE}/search").mock(
        side_effect=[httpx.Response(503), httpx.Response(200)]
    )
    async with client(clock) as http:
        assert (await http.post("/search", json={}, repeatable=True)).status_code == 200
    assert route.call_count == 2


@respx.mock
async def test_patch_is_not_repeated_and_put_is() -> None:
    clock = FakeClock()
    patch = respx.patch(f"{BASE}/item").mock(return_value=httpx.Response(500))
    put = respx.put(f"{BASE}/item").mock(side_effect=[httpx.Response(500), httpx.Response(200)])
    async with client(clock) as http:
        with pytest.raises(ConnectorHttpError):
            await http.request("PATCH", "/item")
        assert (await http.request("PUT", "/item")).status_code == 200
    assert (patch.call_count, put.call_count) == (1, 2)
