"""Errors raised by aiotssdk."""

from __future__ import annotations

from typing import Any


class TssdkError(Exception):
    """Base error."""


class TssdkConnectionError(TssdkError):
    """The device could not be reached, closed the session or did not answer in time."""


class TssdkApiError(TssdkError):
    """The device answered a call or subscription with a WAMP error."""

    def __init__(
        self,
        error: str,
        args: list[Any] | None = None,
        kwargs: dict[str, Any] | None = None,
    ) -> None:
        """Store the WAMP error URI and its payload."""
        super().__init__(error if not args else f"{error}: {args}")
        self.error = error
        self.error_args = args or []
        self.error_kwargs = kwargs or {}


class TssdkNoSuchProcedureError(TssdkApiError):
    """The device does not offer this procedure (``wamp.error.no_such_procedure``)."""


class TssdkInvalidArgumentError(TssdkApiError):
    """The arguments were rejected (``wamp.error.invalid_argument``)."""


class TssdkNotAllowedError(TssdkApiError):
    """The call is not allowed in the current state (``de.teufel.error.not_allowed``)."""


ERRORS: dict[str, type[TssdkApiError]] = {
    "wamp.error.no_such_procedure": TssdkNoSuchProcedureError,
    "wamp.error.invalid_argument": TssdkInvalidArgumentError,
    "de.teufel.error.not_allowed": TssdkNotAllowedError,
}


def api_error(
    error: str, args: list[Any] | None = None, kwargs: dict[str, Any] | None = None
) -> TssdkApiError:
    """Build the most specific error for a WAMP error URI."""
    return ERRORS.get(error, TssdkApiError)(error, args, kwargs)
