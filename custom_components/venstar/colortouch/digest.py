"""HTTP Digest authentication that keeps a nonce in use for as long as the server accepts it.

Every request to these thermostats is a new connection, so an unauthenticated first try costs a
complete extra TLS handshake. The header is therefore sent up front with the last known nonce and
a rising request count, and a new nonce is only taken from a 401 answer.
"""

from __future__ import annotations

import hashlib
import os
from collections.abc import Callable
from urllib.request import parse_http_list, parse_keqv_list

_HASHES: dict[str, Callable[[bytes], str]] = {
    "MD5": lambda data: hashlib.md5(data, usedforsecurity=False).hexdigest(),
    "SHA": lambda data: hashlib.sha1(data, usedforsecurity=False).hexdigest(),
    "SHA-256": lambda data: hashlib.sha256(data).hexdigest(),
    "SHA-512": lambda data: hashlib.sha512(data).hexdigest(),
}


class DigestAuth:
    """Digest state for one user on one thermostat."""

    def __init__(self, username: str, password: str) -> None:
        self._username = username
        self._password = password
        self._challenge: dict[str, str] | None = None
        self._count = 0

    def accept_challenge(self, header: str | None) -> bool:
        """Store the challenge of a 401 answer. False when it is not a usable one."""
        scheme, _, rest = (header or "").partition(" ")
        if scheme.lower() != "digest":
            return False
        try:
            challenge = parse_keqv_list(parse_http_list(rest))
        except (IndexError, ValueError):
            return False
        algorithm = challenge.get("algorithm", "MD5").upper().removesuffix("-SESS")
        if "nonce" not in challenge or "realm" not in challenge or algorithm not in _HASHES:
            return False
        self._challenge = challenge
        self._count = 0
        return True

    def header(self, method: str, uri: str) -> str | None:
        """Return the Authorization header, or None before the first challenge."""
        challenge = self._challenge
        if challenge is None:
            return None
        algorithm = challenge.get("algorithm", "MD5").upper()
        digest = _HASHES[algorithm.removesuffix("-SESS")]

        def hashed(*parts: str) -> str:
            return digest(":".join(parts).encode())

        realm, nonce = challenge["realm"], challenge["nonce"]
        self._count += 1
        count = f"{self._count:08x}"
        cnonce = os.urandom(8).hex()
        secret = hashed(self._username, realm, self._password)
        if algorithm.endswith("-SESS"):
            secret = hashed(secret, nonce, cnonce)
        request = hashed(method, uri)
        offered = [item.strip() for item in challenge.get("qop", "").split(",")]
        with_qop = "auth" in offered
        if with_qop:
            response = hashed(secret, nonce, count, cnonce, "auth", request)
        else:
            response = hashed(secret, nonce, request)

        fields = [
            f'username="{_quote(self._username)}"',
            f'realm="{_quote(realm)}"',
            f'nonce="{_quote(nonce)}"',
            f'uri="{uri}"',
            f'response="{response}"',
        ]
        if "opaque" in challenge:
            fields.append(f'opaque="{_quote(challenge["opaque"])}"')
        if "algorithm" in challenge:
            fields.append(f'algorithm="{challenge["algorithm"]}"')
        if with_qop:
            fields.append(f'qop="auth", nc={count}, cnonce="{cnonce}"')
        return "Digest " + ", ".join(fields)


def _quote(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')
