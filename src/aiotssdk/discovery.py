"""UDP discovery of TSSDK devices.

Devices answer ``{"discoveryType": "device", "discoveryVersion": 1}`` sent to
UDP port 8000 with their id, name, model, color, firmware, MAC and WAMP port.
Unicast works too, which makes it a cheap way to identify a device by address.
"""

from __future__ import annotations

import asyncio
import contextlib
import json
import logging
import socket
from typing import Any

from .exceptions import TssdkConnectionError
from .models import DeviceInfo

_LOGGER = logging.getLogger(__name__)

DISCOVERY_PORT = 8000
BROADCAST = "255.255.255.255"
REQUEST = json.dumps({"discoveryType": "device", "discoveryVersion": 1}).encode()


class _DiscoveryProtocol(asyncio.DatagramProtocol):
    def __init__(self, first_only: bool) -> None:
        self.devices: dict[str, DeviceInfo] = {}
        self.done = asyncio.get_running_loop().create_future()
        self._first_only = first_only

    def datagram_received(self, data: bytes, addr: tuple[str | Any, int]) -> None:
        try:
            payload = json.loads(data)
            info = DeviceInfo.from_response(str(addr[0]), payload)
        except (ValueError, KeyError, TypeError):
            _LOGGER.debug("Ignoring discovery reply from %s: %r", addr[0], data[:200])
            return
        self.devices.setdefault(info.device_id, info)
        if self._first_only and not self.done.done():
            self.done.set_result(None)

    def error_received(self, exc: Exception) -> None:
        _LOGGER.debug("Discovery socket error: %s", exc)


async def discover(
    host: str | None = None, *, port: int = DISCOVERY_PORT, timeout: float = 2.0
) -> list[DeviceInfo]:
    """Find TSSDK devices.

    With ``host``, ask that address only and return as soon as it answers;
    otherwise broadcast and collect every answer until ``timeout``.
    """
    loop = asyncio.get_running_loop()
    if host is None:
        transport, protocol = await loop.create_datagram_endpoint(
            lambda: _DiscoveryProtocol(first_only=False),
            # Replies come from devices on the LAN, so listen on all interfaces.
            local_addr=("0.0.0.0", 0),  # nosec B104
            allow_broadcast=True,
        )
    else:
        try:
            transport, protocol = await loop.create_datagram_endpoint(
                lambda: _DiscoveryProtocol(first_only=True),
                remote_addr=(host, port),
                family=socket.AF_INET,
            )
        except OSError as err:
            _LOGGER.debug("Cannot reach %s: %s", host, err)
            return []
    try:
        if host is None:
            transport.sendto(REQUEST, (BROADCAST, port))
        else:
            transport.sendto(REQUEST)
        with contextlib.suppress(TimeoutError):
            await asyncio.wait_for(asyncio.shield(protocol.done), timeout)
    finally:
        transport.close()
    return list(protocol.devices.values())


async def get_device_info(
    host: str, *, port: int = DISCOVERY_PORT, timeout: float = 2.0
) -> DeviceInfo:
    """Identify the device at ``host``; raises TssdkConnectionError if it does not answer."""
    devices = await discover(host, port=port, timeout=timeout)
    if not devices:
        raise TssdkConnectionError(f"No discovery answer from {host}")
    return devices[0]
