"""A thermostat on a real socket that behaves like the hardware.

It closes the connection after every answer, wants HTTP Digest with a nonce that looks like a Unix
time and changes, and can be slow, lose an answer or drop a connection. It counts every connection
and how many were open at the same time. It does not announce that it closes the connection, which
is the harder case for a client.
"""

from __future__ import annotations

import asyncio
import copy
import hashlib
import json
import re
import ssl
from dataclasses import dataclass, field
from typing import Any
from urllib.parse import parse_qsl, urlsplit

INFO = {
    "name": "Demo",
    "mode": 1,
    "state": 0,
    "activestage": 0,
    "fan": 0,
    "fanstate": 0,
    "tempunits": 0,
    "schedule": 0,
    "schedulepart": 255,
    "away": 0,
    "spacetemp": 71.0,
    "heattemp": 69.0,
    "cooltemp": 76.0,
    "cooltempmin": 35.0,
    "cooltempmax": 99.0,
    "heattempmin": 35.0,
    "heattempmax": 99.0,
    "setpointdelta": 2.0,
    "availablemodes": 0,
}
ROOT = {"api_ver": 7, "type": "residential", "model": "COLORTOUCH", "firmware": "5.1"}
SENSORS = [{"name": "Thermostat", "temp": 72.0, "hum": 41}, {"name": "Space Temp", "temp": 70.0}]
ALERTS = [
    {"name": "Air Filter", "active": True},
    {"name": "UV Lamp", "active": False},
    {"name": "Service", "active": False},
]
RUNTIMES = [
    {"ts": 1, "heat1": 1, "heat2": 0, "cool1": 0, "cool2": 0, "aux1": 0, "aux2": 0, "fc": 0},
    {"ts": 2, "heat1": 33, "heat2": 0, "cool1": 5, "cool2": 0, "aux1": 7, "aux2": 0, "fc": 0},
]

# What can happen to one request.
LOST = "lost"  # not carried out and never answered
UNANSWERED = "unanswered"  # carried out, but the answer never comes
DROPPED = "dropped"  # connection closed without an answer
REFUSED = "refused"  # answered with an error


@dataclass
class Request:
    """One request as it arrived, after authentication."""

    method: str
    path: str
    query: dict[str, str]
    form: dict[str, str]


@dataclass
class FakeThermostat:
    """The device. Change its attributes to change what it answers."""

    username: str | None = None
    password: str | None = None
    pin: str | None = None
    root: dict[str, Any] = field(default_factory=lambda: dict(ROOT))
    info: dict[str, Any] = field(default_factory=lambda: dict(INFO))
    settings: dict[str, Any] = field(default_factory=dict)
    sensors: list[dict[str, Any]] = field(default_factory=lambda: copy.deepcopy(SENSORS))
    alerts: list[dict[str, Any]] = field(default_factory=lambda: copy.deepcopy(ALERTS))
    runtimes: list[dict[str, Any]] = field(default_factory=lambda: copy.deepcopy(RUNTIMES))
    delay: float = 0
    # Setpoint step of the device: accepted values are rounded to it.
    step: float | None = None
    # Answer "success" without doing anything.
    ignore_commands: bool = False

    connections: int = 0
    open_now: int = 0
    most_open: int = 0
    unauthorized: int = 0
    requests: list[Request] = field(default_factory=list)
    auth_counts: list[tuple[str, str]] = field(default_factory=list)
    nonce: int = 1700000000
    host: str = ""
    _faults: list[tuple[str, str]] = field(default_factory=list)
    _always: dict[str, str] = field(default_factory=dict)
    _server: asyncio.Server | None = None

    async def start(self, ssl_context: ssl.SSLContext | None = None) -> None:
        self._server = await asyncio.start_server(self._serve, "127.0.0.1", 0, ssl=ssl_context)
        port = self._server.sockets[0].getsockname()[1]
        self.host = f"127.0.0.1:{port}"

    async def stop(self) -> None:
        if self._server:
            self._server.close()
            self._server.close_clients()
            await self._server.wait_closed()

    def fail_next(self, path: str, *faults: str) -> None:
        """Let the next requests for a path go wrong, one fault each."""
        self._faults += [(path, fault) for fault in faults]

    def fail_always(self, path: str, fault: str | None) -> None:
        """Let every request for a path go wrong, or none any more."""
        self._always.pop(path, None)
        if fault:
            self._always[path] = fault

    def expire_nonce(self) -> None:
        self.nonce += 60

    def posts(self) -> list[Request]:
        return [request for request in self.requests if request.method == "POST"]

    def reset_counts(self) -> None:
        self.connections = self.most_open = self.unauthorized = 0
        self.requests.clear()

    async def _serve(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        self.connections += 1
        self.open_now += 1
        self.most_open = max(self.most_open, self.open_now)
        try:
            await self._handle(reader, writer)
        except (ConnectionError, asyncio.IncompleteReadError):
            pass
        finally:
            self.open_now -= 1
            writer.close()

    async def _handle(self, reader: asyncio.StreamReader, writer: asyncio.StreamWriter) -> None:
        head = (await reader.readuntil(b"\r\n\r\n")).decode()
        method, target, _ = head.split("\r\n", 1)[0].split(" ")
        headers = {
            key.lower(): value.strip()
            for key, _, value in (line.partition(":") for line in head.split("\r\n")[1:] if line)
        }
        body = await reader.readexactly(int(headers.get("content-length", 0)))
        if self.delay:
            await asyncio.sleep(self.delay)
        if self.username and not self._authorized(method, target, headers.get("authorization")):
            self.unauthorized += 1
            challenge = f'Digest qop="auth", realm="thermostat", nonce="{self.nonce}"'
            self._answer(writer, 401, {}, f"WWW-Authenticate: {challenge}\r\n")
            return
        url = urlsplit(target)
        request = Request(
            method, url.path, dict(parse_qsl(url.query)), dict(parse_qsl(body.decode()))
        )
        self.requests.append(request)
        fault = self._always.get(request.path)
        for index, (path, planned) in enumerate(self._faults):
            if path == request.path:
                fault = planned
                del self._faults[index]
                break
        if fault == DROPPED:
            return
        if fault == LOST:
            await reader.read()
            return
        if fault == REFUSED:
            self._answer(writer, 200, {"error": True, "reason": "Not now"})
            return
        if self.pin and request.query.get("pin") != self.pin:
            self._answer(writer, 403, {"error": True, "reason": "PIN"})
            return
        answer = self._carry_out(request)
        if fault == UNANSWERED:
            await reader.read()
            return
        self._answer(writer, 200, answer)

    def _carry_out(self, request: Request) -> dict[str, Any]:
        if request.method == "POST":
            return self._command(request)
        if request.path == "/":
            return self.root
        if request.path == "/query/info":
            return self.info
        if request.path == "/settings":
            name = request.query["q"]
            if name in self.settings:
                return {name: self.settings[name]}
            return {"error": True, "reason": "Unknown setting"}
        name = request.path.rpartition("/")[2]
        return {name: getattr(self, name)}

    def _command(self, request: Request) -> dict[str, Any]:
        if self.ignore_commands:
            return {"success": True}
        for key, text in request.form.items():
            value: float = float(text) if "temp" in key and key != "tempunits" else int(text)
            if self.step and isinstance(value, float):
                value = round(value / self.step) * self.step
            target = self.settings if key in self.settings else self.info
            target[key] = value
        return {"success": True}

    def _authorized(self, method: str, target: str, header: str | None) -> bool:
        if not header:
            return False
        sent = {k: q or p for k, q, p in re.findall(r'(\w+)=(?:"([^"]*)"|([^\s,]+))', header)}
        if sent.get("nonce") != str(self.nonce) or sent.get("uri") != target:
            return False
        self.auth_counts.append((sent["nonce"], sent["nc"]))

        def md5(text: str) -> str:
            return hashlib.md5(text.encode()).hexdigest()

        secret = md5(f"{self.username}:thermostat:{self.password}")
        wanted = md5(
            f"{secret}:{sent['nonce']}:{sent['nc']}:{sent['cnonce']}:auth:"
            + md5(f"{method}:{target}")
        )
        return sent["username"] == self.username and sent["response"] == wanted

    @staticmethod
    def _answer(
        writer: asyncio.StreamWriter, status: int, content: dict[str, Any], extra: str = ""
    ) -> None:
        body = json.dumps(content).encode()
        writer.write(
            f"HTTP/1.1 {status} X\r\n{extra}Content-Type: text/html\r\n"
            f"Content-Length: {len(body)}\r\n\r\n".encode()
            + body
        )
