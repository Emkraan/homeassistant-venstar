"""Errors raised by the thermostat client. No message ever holds a PIN, user or password."""


class VenstarError(Exception):
    """Base class of every client error."""


class VenstarConnectionError(VenstarError):
    """The thermostat could not be reached or dropped the connection."""


class VenstarTimeoutError(VenstarConnectionError):
    """The thermostat did not answer in time. A command may still have been applied."""


class VenstarAuthError(VenstarError):
    """The thermostat refused the user name, password or PIN."""


class VenstarResponseError(VenstarError):
    """The thermostat answered with something that is not a usable answer."""

    def __init__(self, message: str, status: int | None = None) -> None:
        """Keep the HTTP status when that is what made the answer unusable."""
        super().__init__(message)
        self.status = status


class VenstarRefusedError(VenstarError):
    """The thermostat understood a command and refused it."""
