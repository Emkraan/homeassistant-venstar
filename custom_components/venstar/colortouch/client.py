"""Request client: one connection at a time, commands before waiting reads."""

from __future__ import annotations

import asyncio
import json
import logging
import ssl
from collections.abc import AsyncIterator, Mapping
from contextlib import asynccontextmanager
from typing import Any

import aiohttp
from aiohttp import hdrs
from yarl import URL

from .digest import DigestAuth
from .errors import (
    VenstarAuthError,
    VenstarConnectionError,
    VenstarRefusedError,
    VenstarResponseError,
    VenstarTimeoutError,
)
from .model import Identity

_LOGGER = logging.getLogger(__name__)

# A read that times out or loses its connection is tried once more straight away.
READ_ATTEMPTS = 2


async def _without_hidden_retry(
    request: aiohttp.ClientRequest, handler: aiohttp.ClientHandlerType
) -> aiohttp.ClientResponse:
    """Raise our own error for a lost connection.

    aiohttp repeats a GET by itself when it sees one of these errors. That would be a second retry,
    unseen and outside the time limit of a single request.
    """
    try:
        return await handler(request)
    except (aiohttp.ClientOSError, aiohttp.ServerDisconnectedError) as err:
        raise VenstarConnectionError(f"{request.url.path} failed: {type(err).__name__}") from err


class RequestGate:
    """The single lock every request to one thermostat goes through.

    A read holds it for one request. A command holds it until its result is confirmed, and a read
    that is still waiting lets every command go first.
    """

    def __init__(self) -> None:
        self._lock = asyncio.Lock()
        self._commands = 0
        self._no_command = asyncio.Event()
        self._no_command.set()

    @asynccontextmanager
    async def read(self) -> AsyncIterator[None]:
        """Hold the thermostat for one read."""
        while True:
            await self._no_command.wait()
            await self._lock.acquire()
            if not self._commands:
                break
            self._lock.release()
        try:
            yield
        finally:
            self._lock.release()

    @asynccontextmanager
    async def command(self) -> AsyncIterator[None]:
        """Hold the thermostat for a command and its confirmation."""
        self._commands += 1
        self._no_command.clear()
        try:
            async with self._lock:
                yield
        finally:
            self._commands -= 1
            if not self._commands:
                self._no_command.set()


class ThermostatClient:
    """Talks to one thermostat."""

    def __init__(
        self,
        host: str,
        *,
        gate: RequestGate,
        timeout: float,
        ssl_context: ssl.SSLContext | None = None,
        username: str | None = None,
        password: str | None = None,
        pin: str | None = None,
    ) -> None:
        """Create the client. Call from a running event loop; ``ssl_context`` selects HTTPS."""
        self._base = f"{'https' if ssl_context else 'http'}://{host}"
        self._gate = gate
        self._timeout = timeout
        self._auth = (
            DigestAuth(username, password)
            if username is not None and password is not None
            else None
        )
        self._pin = str(pin).zfill(4) if pin else None
        self.connections = 0
        # The thermostat closes the connection after every answer, announced or not, so a pooled
        # connection would only be found dead by the next request. One connection, never reused,
        # and no second attempt in parallel while the first one is still connecting.
        self._session = aiohttp.ClientSession(
            connector=aiohttp.TCPConnector(
                ssl=ssl_context or True,
                force_close=True,
                limit=1,
                happy_eyeballs_delay=None,
                resolver=aiohttp.ThreadedResolver(),
            ),
            cookie_jar=aiohttp.DummyCookieJar(),
            middlewares=(_without_hidden_retry,),
        )

    async def close(self) -> None:
        """Close the session."""
        await self._session.close()

    async def identity(self) -> Identity:
        """Read the model, firmware and API version."""
        return Identity.from_answer(await self._read("/"))

    async def info(self) -> dict[str, Any]:
        """Read the current state."""
        return _checked_info(await self._read("/query/info"))

    async def setting(self, name: str) -> Any:
        """Read one setting. None when the thermostat answers that it does not have it."""
        try:
            return (await self._read("/settings", {"q": name})).get(name)
        except VenstarResponseError as err:
            if err.status in (400, 404):
                return None
            raise

    async def collection(self, name: str) -> list[dict[str, Any]]:
        """Read ``sensors``, ``alerts`` or ``runtimes``."""
        items = (await self._read(f"/query/{name}")).get(name)
        if not isinstance(items, list):
            raise VenstarResponseError(f"The answer to /query/{name} holds no {name}")
        return [item for item in items if isinstance(item, dict)]

    @asynccontextmanager
    async def command(self) -> AsyncIterator[CommandLink]:
        """Reserve the thermostat for a command, ahead of every waiting read."""
        async with self._gate.command():
            yield CommandLink(self)

    async def _read(self, path: str, query: Mapping[str, str] | None = None) -> dict[str, Any]:
        """Read with one immediate retry. A command may go in between the two tries."""
        for attempt in range(1, READ_ATTEMPTS + 1):
            try:
                async with self._gate.read():
                    return await self._request(hdrs.METH_GET, path, query)
            except VenstarConnectionError as err:
                if attempt == READ_ATTEMPTS:
                    raise
                _LOGGER.debug("%s, trying once more", err)
        raise AssertionError("unreachable")

    async def _request(
        self,
        method: str,
        path: str,
        query: Mapping[str, str] | None = None,
        form: Mapping[str, str] | None = None,
    ) -> dict[str, Any]:
        """Send one request. The caller holds the gate."""
        params = dict(query or {})
        if self._pin:
            params["pin"] = self._pin
        url = URL(self._base + path).with_query(params)
        status, challenge, body = await self._exchange(method, url, path, form)
        if status == 401 and self._auth and self._auth.accept_challenge(challenge):
            status, challenge, body = await self._exchange(method, url, path, form)
        if status in (401, 403):
            raise VenstarAuthError("The thermostat refused the credentials")
        if status >= 400:
            raise VenstarResponseError(f"{path} answered with HTTP status {status}", status)
        try:
            answer = json.loads(body.decode("utf-8", "replace"))
        except ValueError as err:
            raise VenstarResponseError(f"{path} did not answer with JSON") from err
        if not isinstance(answer, dict):
            raise VenstarResponseError(f"{path} did not answer with a JSON object")
        return answer

    async def _exchange(
        self, method: str, url: URL, path: str, form: Mapping[str, str] | None
    ) -> tuple[int, str | None, bytes]:
        """Open one connection and return status, challenge and body."""
        if self._session.closed:
            raise VenstarConnectionError(f"{path} was not sent: the client is closed")
        headers = {}
        if self._auth and (value := self._auth.header(method, url.raw_path_qs)):
            headers[hdrs.AUTHORIZATION] = value
        self.connections += 1
        try:
            async with (
                asyncio.timeout(self._timeout),
                self._session.request(
                    method,
                    url,
                    data=form,
                    headers=headers,
                    allow_redirects=False,
                    timeout=aiohttp.ClientTimeout(total=None),
                ) as response,
            ):
                body = await response.read()
                return response.status, response.headers.get(hdrs.WWW_AUTHENTICATE), body
        except TimeoutError as err:
            raise VenstarTimeoutError(f"{path} was not answered in {self._timeout:g} s") from err
        except (aiohttp.ClientError, OSError) as err:
            raise VenstarConnectionError(f"{path} failed: {type(err).__name__}") from err


class CommandLink:
    """Requests allowed while a command holds the thermostat."""

    def __init__(self, client: ThermostatClient) -> None:
        self._client = client

    async def post(self, path: str, form: Mapping[str, str]) -> None:
        """Send a command once. It is never repeated here, because it may have been applied."""
        answer = await self._client._request(hdrs.METH_POST, path, form=form)
        if "success" not in answer:
            raise VenstarRefusedError(str(answer.get("reason") or "no reason given"))

    async def info(self) -> dict[str, Any]:
        """Read the state back."""
        return _checked_info(await self._read("/query/info"))

    async def setting(self, name: str) -> Any:
        """Read one setting back."""
        return (await self._read("/settings", {"q": name})).get(name)

    async def _read(self, path: str, query: Mapping[str, str] | None = None) -> dict[str, Any]:
        for attempt in range(1, READ_ATTEMPTS + 1):
            try:
                return await self._client._request(hdrs.METH_GET, path, query)
            except VenstarConnectionError:
                if attempt == READ_ATTEMPTS:
                    raise
        raise AssertionError("unreachable")


def _checked_info(info: dict[str, Any]) -> dict[str, Any]:
    """Refuse an answer without a mode, so an error object never replaces good values."""
    if "mode" not in info:
        raise VenstarResponseError("/query/info answered without a mode")
    return info
