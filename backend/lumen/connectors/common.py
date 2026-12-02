"""Shared helpers every connector MUST use (DESIGN §8.2): an HTTP client with timeouts,
retries with backoff, `Retry-After` support, a per-connector request rate limit, and
credentials kept out of errors."""

from __future__ import annotations

import asyncio
import ipaddress
import socket
import time
from collections.abc import Awaitable, Callable, Iterable
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from types import TracebackType
from typing import Any
from urllib.parse import urlsplit, urlunsplit

import httpx

from lumen.connectors.base import ConnectorError
from lumen.log import REDACTED, redact_text

RETRY_STATUS = {408, 429, 500, 502, 503, 504}
# Methods that do the same thing when sent twice (RFC 9110 §9.2.2): retried by default.
REPEATABLE_METHODS = {"GET", "HEAD", "OPTIONS", "PUT", "DELETE"}
# Failures where the request never reached the server: always safe to send again.
NOT_SENT = (httpx.ConnectError, httpx.ConnectTimeout, httpx.PoolTimeout)


@dataclass(frozen=True)
class HttpOptions:
    """Time limits, retries and rate limit for one connector's requests."""

    timeout_seconds: float = 30.0
    connect_timeout_seconds: float = 10.0
    max_attempts: int = 5
    backoff_seconds: float = 1.0  # first wait; doubles each retry
    max_wait_seconds: float = 300.0  # longest wait, also for Retry-After
    requests_per_second: float | None = None  # None: no limit


class ConnectorHttpError(ConnectorError):
    """A request failed (after retries, if it was worth retrying). The message never holds
    credentials or the URL's query string."""

    code = "connector_http_error"

    def __init__(self, message: str, status_code: int | None = None) -> None:
        super().__init__(message)
        self.status_code = status_code


class PrivateNetworkError(ConnectorError):
    """A URL targets a private, loopback, link-local, or otherwise non-global address."""

    code = "private_network_blocked"


async def validate_public_url(url: str, *, allow_private_network: bool = False) -> None:
    """Reject URLs that resolve to non-global addresses unless an admin opts in."""
    try:
        parsed = urlsplit(url)
        hostname = parsed.hostname
        port = parsed.port
    except ValueError:
        raise PrivateNetworkError("URL is invalid") from None
    if parsed.scheme.lower() not in {"http", "https"} or not hostname:
        raise PrivateNetworkError("URL must use http or https and include a hostname")
    if parsed.username is not None or parsed.password is not None:
        raise PrivateNetworkError("URLs with embedded credentials are not allowed")
    if allow_private_network:
        return

    try:
        addresses = [ipaddress.ip_address(hostname)]
    except ValueError:
        try:
            results = await asyncio.to_thread(
                socket.getaddrinfo, hostname, port, type=socket.SOCK_STREAM
            )
            addresses = [ipaddress.ip_address(result[4][0]) for result in results]
        except (OSError, ValueError, IndexError):
            raise PrivateNetworkError("URL hostname could not be safely resolved") from None

    if not addresses or any(not address.is_global for address in addresses):
        raise PrivateNetworkError(
            "private, loopback, link-local, and non-global network targets are blocked; "
            "enable allow_private_network only for a trusted intranet"
        )


class ConnectorHttp:
    """An httpx client for one connector. Use as `async with ConnectorHttp(...) as http`."""

    def __init__(
        self,
        base_url: str = "",
        *,
        headers: dict[str, str] | None = None,
        auth: httpx.Auth | None = None,
        secrets: Iterable[str] = (),
        options: HttpOptions | None = None,
        transport: httpx.AsyncBaseTransport | None = None,
        sleep: Callable[[float], Awaitable[None]] = asyncio.sleep,
        monotonic: Callable[[], float] = time.monotonic,
    ) -> None:
        self.options = options or HttpOptions()
        self.client = httpx.AsyncClient(
            base_url=base_url,
            headers=headers,
            auth=auth,
            transport=transport,
            timeout=httpx.Timeout(
                self.options.timeout_seconds, connect=self.options.connect_timeout_seconds
            ),
        )
        # Longest first, so a secret that contains another is replaced whole.
        self._secrets = sorted((s for s in secrets if s), key=len, reverse=True)
        self._sleep = sleep
        self._monotonic = monotonic
        self._rate_lock = asyncio.Lock()
        self._next_start = 0.0

    async def __aenter__(self) -> ConnectorHttp:
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        tb: TracebackType | None,
    ) -> None:
        await self.aclose()

    async def aclose(self) -> None:
        """Close the connections."""
        await self.client.aclose()

    async def get(self, url: str, **kwargs: Any) -> httpx.Response:
        """GET with retries; see `request`."""
        return await self.request("GET", url, **kwargs)

    async def post(self, url: str, *, repeatable: bool = False, **kwargs: Any) -> httpx.Response:
        """POST; pass `repeatable=True` only if sending it twice is harmless (a search that
        only reads). See `request`."""
        return await self.request("POST", url, repeatable=repeatable, **kwargs)

    async def request(
        self, method: str, url: str, *, repeatable: bool | None = None, **kwargs: Any
    ) -> httpx.Response:
        """Send a request; return any response below 400, raise ConnectorHttpError for the
        rest. Requests safe to send twice (GET, HEAD, OPTIONS, PUT, DELETE, or
        `repeatable=True`) are retried after timeouts, connection errors, 408, 429 and 5xx,
        with backoff or the server's Retry-After. Others (POST, PATCH) are retried only
        when the server can't have acted on them: the connection failed, or it said 429."""
        if repeatable is None:
            repeatable = method.upper() in REPEATABLE_METHODS
        attempts = self.options.max_attempts
        for attempt in range(1, attempts + 1):
            await self._wait_for_rate_limit()
            try:
                response = await self.client.request(method, url, **kwargs)
            except httpx.TransportError as error:
                if attempt == attempts or not (repeatable or isinstance(error, NOT_SENT)):
                    raise self._error(
                        f"{type(error).__name__}: {error}", method, url, attempt
                    ) from None
                await self._sleep(self._backoff(attempt))
                continue
            if response.status_code < 400:
                return response
            status = response.status_code
            retry = status == 429 or (repeatable and status in RETRY_STATUS)
            if not retry or attempt == attempts:
                raise self._error(
                    f"HTTP {response.status_code}", method, url, attempt, response.status_code
                )
            await self._sleep(self._retry_wait(response, attempt))
        raise AssertionError("unreachable")  # pragma: no cover

    def _backoff(self, attempt: int) -> float:
        wait: float = self.options.backoff_seconds * 2 ** (attempt - 1)
        return min(wait, self.options.max_wait_seconds)

    def _retry_wait(self, response: httpx.Response, attempt: int) -> float:
        """Seconds from Retry-After (seconds or an HTTP date), else the backoff."""
        value = response.headers.get("Retry-After", "").strip()
        if not value:
            return self._backoff(attempt)
        try:
            seconds = float(value)
        except ValueError:
            try:
                when = parsedate_to_datetime(value)
            except (TypeError, ValueError):
                return self._backoff(attempt)
            seconds = (when - datetime.now(UTC)).total_seconds()
        return min(max(seconds, 0.0), self.options.max_wait_seconds)

    async def _wait_for_rate_limit(self) -> None:
        """Space request starts at least 1/requests_per_second apart."""
        if not self.options.requests_per_second:
            return
        async with self._rate_lock:
            now = self._monotonic()
            if self._next_start > now:
                await self._sleep(self._next_start - now)
                now = self._next_start
            self._next_start = now + 1.0 / self.options.requests_per_second

    def _error(
        self, what: str, method: str, url: str, attempt: int, status: int | None = None
    ) -> ConnectorHttpError:
        tries = f" after {attempt} attempts" if attempt > 1 else ""
        target = urlunsplit(urlsplit(url)._replace(query="", fragment=""))
        return ConnectorHttpError(self.redact(f"{method} {target} failed{tries}: {what}"), status)

    def redact(self, text: str) -> str:
        """`text` without this connector's credentials or other key-like values."""
        for secret in self._secrets:
            text = text.replace(secret, REDACTED)
        return redact_text(text)
