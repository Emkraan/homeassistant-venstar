"""Async client for the local API of Venstar ColorTouch and Explorer thermostats."""

from .client import CommandLink, RequestGate, ThermostatClient
from .errors import (
    VenstarAuthError,
    VenstarConnectionError,
    VenstarError,
    VenstarRefusedError,
    VenstarResponseError,
    VenstarTimeoutError,
)
from .model import Identity, Thermostat

__all__ = [
    "CommandLink",
    "Identity",
    "RequestGate",
    "Thermostat",
    "ThermostatClient",
    "VenstarAuthError",
    "VenstarConnectionError",
    "VenstarError",
    "VenstarRefusedError",
    "VenstarResponseError",
    "VenstarTimeoutError",
]
