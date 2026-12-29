"""The client on its own: authentication, TLS and errors."""

from __future__ import annotations

import datetime
import importlib
import pathlib
import ssl

import pytest
from cryptography import x509
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric import rsa
from cryptography.x509.oid import NameOID
from homeassistant.util.ssl import get_default_no_verify_context

from custom_components.venstar.colortouch import (
    RequestGate,
    ThermostatClient,
    VenstarAuthError,
    VenstarResponseError,
    VenstarTimeoutError,
)
from custom_components.venstar.colortouch.digest import DigestAuth

from .fake_thermostat import LOST, FakeThermostat

LIBRARY = pathlib.Path(__file__).parents[1] / "custom_components" / "venstar" / "colortouch"


@pytest.fixture
async def client(thermostat):
    thermostat.username, thermostat.password = "user", 'se"cret'
    client = ThermostatClient(
        thermostat.host,
        gate=RequestGate(),
        timeout=0.25,
        username="user",
        password='se"cret',
        pin="12",
    )
    yield client
    await client.close()


async def test_nonce_is_reused_and_replaced_after_a_401(thermostat, client):
    for _ in range(3):
        await client.info()
    assert thermostat.unauthorized == 1
    assert thermostat.connections == 4
    thermostat.reset_counts()
    thermostat.expire_nonce()
    await client.setting("hum_setpoint")
    await client.info()
    assert thermostat.unauthorized == 1
    assert thermostat.connections == 3
    assert thermostat.auth_counts[-2:] == [
        (str(thermostat.nonce), "00000001"),
        (str(thermostat.nonce), "00000002"),
    ]


async def test_wrong_password_costs_two_requests_and_raises(thermostat, client):
    thermostat.password = "other"
    with pytest.raises(VenstarAuthError):
        await client.info()
    assert thermostat.connections == 2


async def test_errors_hold_no_secrets(thermostat, client):
    thermostat.fail_always("/query/info", LOST)
    with pytest.raises(VenstarTimeoutError) as caught:
        await client.info()
    assert "pin" not in str(caught.value)
    assert "0012" not in str(caught.value)


async def test_an_error_object_is_not_a_state(thermostat, client):
    thermostat.info = {"error": True, "reason": "busy"}
    with pytest.raises(VenstarResponseError):
        await client.info()


def test_digest_matches_the_example_of_rfc_2617(monkeypatch):
    monkeypatch.setattr("os.urandom", lambda _: bytes.fromhex("0a4f113b"))
    auth = DigestAuth("Mufasa", "Circle Of Life")
    assert auth.header("GET", "/dir/index.html") is None
    assert auth.accept_challenge(
        'Digest realm="testrealm@host.com", qop="auth,auth-int", '
        'nonce="dcd98b7102dd2f0e8b11d0f600bfb0c093", opaque="5ccc069c403ebaf9f0171e9517f40e41"'
    )
    header = auth.header("GET", "/dir/index.html")
    assert 'response="6629fae49393a05397450978507c4ef1"' in header
    assert 'qop="auth", nc=00000001, cnonce="0a4f113b"' in header


@pytest.mark.parametrize("header", [None, "", 'Basic realm="x"', "Digest", 'Digest realm="x"'])
def test_unusable_challenges(header):
    assert not DigestAuth("user", "secret").accept_challenge(header)


async def test_https_with_a_self_signed_certificate(hass, tmp_path, socket_enabled):
    key = rsa.generate_private_key(public_exponent=65537, key_size=2048)
    name = x509.Name([x509.NameAttribute(NameOID.COMMON_NAME, "thermostat")])
    now = datetime.datetime.now(datetime.UTC)
    certificate = (
        x509.CertificateBuilder()
        .subject_name(name)
        .issuer_name(name)
        .public_key(key.public_key())
        .serial_number(1)
        .not_valid_before(now - datetime.timedelta(days=1))
        .not_valid_after(now + datetime.timedelta(days=1))
        .sign(key, hashes.SHA256())
    )
    pem = tmp_path / "server.pem"
    pem.write_bytes(
        key.private_bytes(
            serialization.Encoding.PEM,
            serialization.PrivateFormat.PKCS8,
            serialization.NoEncryption(),
        )
        + certificate.public_bytes(serialization.Encoding.PEM)
    )
    server = ssl.SSLContext(ssl.PROTOCOL_TLS_SERVER)
    server.load_cert_chain(pem)
    server.maximum_version = ssl.TLSVersion.TLSv1_2
    server.set_ciphers("ECDHE-RSA-AES256-GCM-SHA384")

    device = FakeThermostat(username="user", password="secret")
    await device.start(server)
    client = ThermostatClient(
        device.host,
        gate=RequestGate(),
        timeout=5,
        ssl_context=get_default_no_verify_context(),
        username="user",
        password="secret",
    )
    try:
        assert (await client.identity()).model == "COLORTOUCH"
        assert (await client.info())["mode"] == 1
        assert device.connections == 3
    finally:
        await client.close()
        await device.stop()


def test_library_modules_load_from_the_integration():
    for path in LIBRARY.glob("*.py"):
        name = "custom_components.venstar.colortouch"
        if path.stem != "__init__":
            name += f".{path.stem}"
        assert importlib.import_module(name).__name__ == name
        assert "homeassistant" not in path.read_text()
