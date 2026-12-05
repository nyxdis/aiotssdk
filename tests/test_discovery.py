"""Tests for UDP discovery against a local fake responder."""

from __future__ import annotations

import asyncio
from collections.abc import AsyncIterator
import json
from typing import Any

import pytest

from aiotssdk import DeviceInfo, TssdkConnectionError, discover, get_device_info

RESPONSE = {
    "colorId": 1,
    "colorName": "White",
    "deviceId": "00000000-0000-4000-8000-000000000001",
    "deviceName": "Teufel STEREO M 2",
    "discoveryType": "device",
    "discoveryVersion": 1,
    "firmwareVersion": "1.5.1",
    "macAddress": "02:00:00:00:00:01",
    "modelId": 35,
    "modelName": "Stereo_M_2",
    "productName": "Teufel STEREO M 2",
    "wampPort": 8001,
}


class Responder(asyncio.DatagramProtocol):
    def __init__(self, replies: list[bytes]) -> None:
        self.replies = replies
        self.requests: list[Any] = []

    def connection_made(self, transport: asyncio.BaseTransport) -> None:
        self.transport = transport

    def datagram_received(self, data: bytes, addr: tuple[str, int]) -> None:
        self.requests.append(json.loads(data))
        for reply in self.replies:
            self.transport.sendto(reply, addr)  # type: ignore[attr-defined]


@pytest.fixture
async def responder(
    request: pytest.FixtureRequest,
) -> AsyncIterator[tuple[Responder, int]]:
    replies = getattr(request, "param", [json.dumps(RESPONSE).encode()])
    loop = asyncio.get_running_loop()
    transport, protocol = await loop.create_datagram_endpoint(
        lambda: Responder(replies), local_addr=("127.0.0.1", 0)
    )
    yield protocol, transport.get_extra_info("sockname")[1]
    transport.close()


async def test_get_device_info(responder: tuple[Responder, int]) -> None:
    protocol, port = responder
    info = await get_device_info("127.0.0.1", port=port)
    assert protocol.requests == [{"discoveryType": "device", "discoveryVersion": 1}]
    assert info == DeviceInfo(
        host="127.0.0.1",
        device_id="00000000-0000-4000-8000-000000000001",
        name="Teufel STEREO M 2",
        model_id=35,
        model_name="Stereo_M_2",
        product_name="Teufel STEREO M 2",
        color_id=1,
        color_name="White",
        firmware_version="1.5.1",
        mac_address="02:00:00:00:00:01",
        wamp_port=8001,
    )


@pytest.mark.parametrize(
    "responder",
    [
        [
            b'{"error": "discovery request had unsupported version"}',
            b"not json",
            b"[1, 2]",
            json.dumps(RESPONSE).encode(),
            json.dumps(RESPONSE).encode(),
        ]
    ],
    indirect=True,
)
async def test_ignores_bad_replies_and_duplicates(
    responder: tuple[Responder, int],
) -> None:
    _, port = responder
    devices = await discover("127.0.0.1", port=port, timeout=0.5)
    assert [d.device_id for d in devices] == [RESPONSE["deviceId"]]


@pytest.mark.parametrize("responder", [[]], indirect=True)
async def test_no_answer(responder: tuple[Responder, int]) -> None:
    _, port = responder
    with pytest.raises(TssdkConnectionError, match="No discovery answer"):
        await get_device_info("127.0.0.1", port=port, timeout=0.2)


async def test_unresolvable_host_raises_connection_error() -> None:
    with pytest.raises(TssdkConnectionError, match="No discovery answer"):
        await get_device_info("no-such-speaker.invalid", timeout=0.2)


async def test_broadcast_collects_until_timeout(
    monkeypatch: pytest.MonkeyPatch, responder: tuple[Responder, int]
) -> None:
    _, port = responder
    monkeypatch.setattr("aiotssdk.discovery.BROADCAST", "127.0.0.1")
    devices = await discover(port=port, timeout=0.3)
    assert len(devices) == 1
