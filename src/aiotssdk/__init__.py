"""Async client for Teufel TSSDK audio devices."""

from __future__ import annotations

from importlib.metadata import PackageNotFoundError, version

from .client import DEFAULT_PORT, TssdkClient
from .discovery import DISCOVERY_PORT, discover, get_device_info
from .exceptions import (
    TssdkApiError,
    TssdkConnectionError,
    TssdkError,
    TssdkInvalidArgumentError,
    TssdkNoSuchProcedureError,
    TssdkNotAllowedError,
)
from .models import CallResult, DeviceInfo, Event

try:
    __version__ = version("aiotssdk")
except PackageNotFoundError:  # pragma: no cover
    __version__ = "0.0.0"

__all__ = [
    "DEFAULT_PORT",
    "DISCOVERY_PORT",
    "CallResult",
    "DeviceInfo",
    "Event",
    "TssdkApiError",
    "TssdkClient",
    "TssdkConnectionError",
    "TssdkError",
    "TssdkInvalidArgumentError",
    "TssdkNoSuchProcedureError",
    "TssdkNotAllowedError",
    "__version__",
    "discover",
    "get_device_info",
]
