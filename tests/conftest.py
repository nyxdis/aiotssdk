"""A fake TSSDK device: a minimal WAMP router served by a real aiohttp test server.

Property values and error URIs are taken from a Teufel STEREO M 2 (firmware 1.5.1).
"""

from __future__ import annotations

from collections.abc import AsyncIterator
import copy
import itertools
import json
from typing import Any

from aiohttp import WSMsgType, web
from aiohttp.test_utils import TestServer
import pytest

from aiotssdk import TssdkClient

PROPERTIES: dict[str, Any] = {
    "device.name": "Teufel STEREO M 2",
    "audiocontrol.volume": 31,
    "audiocontrol.mute": False,
    "playback.playback_state": "NoMediaPresent",
    "power.standby.state": "Active",
    "audiocontrol.eq.graphic.bands": [
        {"gain": 0, "id": "treble", "max": 10, "min": -10, "step": 1},
        {"gain": 0, "id": "mid", "max": 10, "min": -10, "step": 1},
        {"gain": 0, "id": "bass", "max": 10, "min": -10, "step": 1},
    ],
}
NOT_ALLOWED = {"playback.position.get", "playback.seek"}


class FakeDevice:
    """Routes WAMP messages like the device does and records what it received."""

    def __init__(self) -> None:
        self.properties = copy.deepcopy(PROPERTIES)
        self.received: list[list[Any]] = []
        self.subscriptions: dict[int, str] = {}
        self.sockets: list[web.WebSocketResponse] = []
        self.ids = itertools.count(1000)
        self.welcome: list[Any] | None = None
        self.silent: set[str] = set()
        self.reject_subscribe: set[str] = set()
        self.goodbye_received = False

    async def publish(self, topic: str, *args: Any, **kwargs: Any) -> None:
        """Send an EVENT to every socket subscribed to ``topic``."""
        for ws in self.sockets:
            for sub_id, sub_topic in self.subscriptions.items():
                if sub_topic == topic and not ws.closed:
                    msg: list[Any] = [36, sub_id, next(self.ids), {}, list(args)]
                    if kwargs:
                        msg.append(kwargs)
                    await ws.send_str(json.dumps(msg))

    async def handler(self, request: web.Request) -> web.WebSocketResponse:
        ws = web.WebSocketResponse(protocols=("wamp.2.json",), autoping=False)
        await ws.prepare(request)
        self.sockets.append(ws)
        async for msg in ws:
            if msg.type is not WSMsgType.TEXT:
                continue
            data = json.loads(msg.data)
            self.received.append(data)
            reply = await self.route(data)
            if reply is not None:
                await ws.send_str(json.dumps(reply))
        return ws

    async def route(self, data: list[Any]) -> list[Any] | None:
        kind = data[0]
        if kind == 1:
            return self.welcome or [2, 4242, {"roles": {"broker": {}, "dealer": {}}}]
        if kind == 6:
            self.goodbye_received = True
            return [6, {}, "wamp.close.goodbye_and_out"]
        if kind == 32:
            topic = data[3]
            if topic in self.reject_subscribe:
                return [8, 32, data[1], {}, "wamp.error.invalid_uri"]
            sub_id = next(self.ids)
            self.subscriptions[sub_id] = topic
            return [33, data[1], sub_id]
        if kind == 34:
            self.subscriptions.pop(data[2], None)
            return [35, data[1]]
        if kind == 48:
            return await self.call(data)
        return None

    async def call(self, data: list[Any]) -> list[Any] | None:
        request_id, procedure = data[1], data[3]
        args = data[4] if len(data) > 4 else []
        if procedure in self.silent:
            return None
        if procedure in NOT_ALLOWED:
            return [8, 48, request_id, {}, "de.teufel.error.not_allowed", [], {}]
        if procedure == "echo":
            return [50, request_id, {}, args, data[5] if len(data) > 5 else {}]
        if procedure == "noresult":
            return [50, request_id, {}]
        name, _, verb = procedure.rpartition(".")
        if verb == "get" and name in self.properties:
            return [50, request_id, {}, [self.properties[name]], {}]
        if verb == "set" and name in self.properties:
            if len(args) != 1:
                return [8, 48, request_id, {}, "wamp.error.invalid_argument", [], {}]
            if self.properties[name] != args[0]:
                self.properties[name] = args[0]
                await self.publish(name, args[0])
            return [50, request_id, {}, [None], {}]
        if procedure == "playback.pause":
            self.properties["playback.playback_state"] = "Paused"
            await self.publish("playback.playback_state", "Paused")
            return [50, request_id, {}, [None], {}]
        return [8, 48, request_id, {}, "wamp.error.no_such_procedure", [], {}]


@pytest.fixture
def device() -> FakeDevice:
    return FakeDevice()


@pytest.fixture
async def server(device: FakeDevice) -> AsyncIterator[TestServer]:
    app = web.Application()
    app.router.add_get("/", device.handler)
    server = TestServer(app)
    await server.start_server()
    yield server
    for ws in device.sockets:
        await ws.close()
    await server.close()


@pytest.fixture
async def client(server: TestServer) -> AsyncIterator[TssdkClient]:
    tssdk = TssdkClient(server.host, port=server.port, timeout=1.0)
    await tssdk.connect()
    yield tssdk
    await tssdk.close()
