"""Errors of the Google part. The messages never contain tokens, so they are safe to log."""


class GoogleError(Exception):
    """A Google API call failed. .status is the HTTP status when there is one."""

    def __init__(self, message: str, status: int | None = None, reason: str | None = None):
        super().__init__(message)
        self.status = status
        self.reason = reason


class NotConnected(GoogleError):
    """The user has not connected a Google account yet."""


class ReconnectNeeded(GoogleError):
    """
    The refresh token no longer works (user removed access, password changed,
    or the 7-day limit of apps in "Testing" mode). The user must connect again.
    """


class ScopeMissing(GoogleError):
    """The user connected Google but did not tick the box for this permission."""
