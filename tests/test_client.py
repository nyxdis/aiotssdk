"""Tests for TssdkClient against the fake device."""

from __future__ import annotations

import asyncio
import socket
from typing import Any

from aiohttp.test_utils import TestServer, unused_port
import pytest

from aiotssdk import (
    Event,
    TssdkApiError,
    TssdkClient,
    TssdkConnectionError,
    TssdkInvalidArgumentError,
    TssdkNoSuchProcedureError,
    TssdkNotAllowedError,
)

from .conftest import FakeDevice


async def wait_for(predicate: Any, timeout: float = 1.0) -> None:
    async with asyncio.timeout(timeout):
        while not predicate():
            await asyncio.sleep(0.01)


async def test_connect_joins_realm(client: TssdkClient, device: FakeDevice) -> None:
    assert client.connected
    assert client.session_id == 4242
    hello = device.received[0]
    assert hello[:2] == [1, "teufel"]
    assert set(hello[2]["roles"]) == {"caller", "subscriber"}


async def test_connect_twice_is_noop(client: TssdkClient, device: FakeDevice) -> None:
    await client.connect()
    assert [m[0] for m in device.received].count(1) == 1


async def test_get_and_set(client: TssdkClient, device: FakeDevice) -> None:
    assert await client.get("audiocontrol.volume") == 31
    await client.set("audiocontrol.volume", 40)
    assert device.properties["audiocontrol.volume"] == 40
    assert device.received[-1][3:] == ["audiocontrol.volume.set", [40]]
    bands = await client.get("audiocontrol.eq.graphic.bands")
    assert [b["id"] for b in bands] == ["treble", "mid", "bass"]


async def test_call_without_args_sends_no_args(
    client: TssdkClient, device: FakeDevice
) -> None:
    result = await client.call("playback.pause")
    assert result.value is None
    assert device.received[-1] == [48, device.received[-1][1], {}, "playback.pause"]


async def test_call_results(client: TssdkClient) -> None:
    result = await client.call("echo", 1, "two", key="value")
    assert result.args == [1, "two"]
    assert result.kwargs == {"key": "value"}
    assert result.value == 1
    empty = await client.call("noresult")
    assert empty.args == []
    assert empty.value is None


@pytest.mark.parametrize(
    ("procedure", "error"),
    [
        ("does.not.exist", TssdkNoSuchProcedureError),
        ("playback.seek", TssdkNotAllowedError),
    ],
)
async def test_call_errors(
    client: TssdkClient, procedure: str, error: type[TssdkApiError]
) -> None:
    with pytest.raises(error) as info:
        await client.call(procedure, 12)
    assert info.value.error_args == []


async def test_invalid_argument(client: TssdkClient) -> None:
    with pytest.raises(TssdkInvalidArgumentError, match="invalid_argument"):
        await client.call("audiocontrol.volume.set", 1, 2)


async def test_unknown_error_uri(client: TssdkClient, device: FakeDevice) -> None:
    async def custom(data: list[Any]) -> list[Any]:
        return [8, 48, data[1], {}, "de.teufel.error.not_connected", ["eth0"], {"a": 1}]

    device.call = custom  # type: ignore[method-assign]
    with pytest.raises(TssdkApiError) as info:
        await client.get("connectivity.ethernet.dhcp")
    assert type(info.value) is TssdkApiError
    assert info.value.error == "de.teufel.error.not_connected"
    assert info.value.error_args == ["eth0"]
    assert info.value.error_kwargs == {"a": 1}


async def test_call_timeout(client: TssdkClient, device: FakeDevice) -> None:
    device.silent.add("slow")
    with pytest.raises(TssdkConnectionError, match="No answer") as info:
        await client.call("slow", "secret-value")
    assert "slow" in str(info.value)
    assert "secret-value" not in str(info.value)
    # the connection is still usable afterwards
    assert await client.get("device.name") == "Teufel STEREO M 2"


async def test_concurrent_calls(client: TssdkClient) -> None:
    results = await asyncio.gather(*(client.call("echo", i) for i in range(20)))
    assert [r.value for r in results] == list(range(20))


async def test_subscribe_receives_events(
    client: TssdkClient, device: FakeDevice
) -> None:
    events: list[Event] = []
    remove = await client.subscribe("audiocontrol.volume", events.append)
    await client.set("audiocontrol.volume", 45)
    await wait_for(lambda: events)
    assert events[0].topic == "audiocontrol.volume"
    assert events[0].value == 45
    await remove()
    assert not device.subscriptions
    await client.set("audiocontrol.volume", 50)
    await client.get("device.name")
    assert len(events) == 1


async def test_event_payloads(client: TssdkClient, device: FakeDevice) -> None:
    events: list[Event] = []
    await client.subscribe("custom", events.append)
    await device.publish("custom")
    await device.publish("custom", 1, key="v")
    await wait_for(lambda: len(events) == 2)
    assert events[0].args == [] and events[0].value is None
    assert events[1].args == [1] and events[1].kwargs == {"key": "v"}


async def test_two_callbacks_share_one_subscription(
    client: TssdkClient, device: FakeDevice
) -> None:
    first: list[Event] = []
    second: list[Event] = []
    remove_first = await client.subscribe("audiocontrol.mute", first.append)
    await client.subscribe("audiocontrol.mute", second.append)
    assert len(device.subscriptions) == 1
    await remove_first()
    assert len(device.subscriptions) == 1
    await client.set("audiocontrol.mute", True)
    await wait_for(lambda: second)
    assert not first


async def test_failing_callback_does_not_stop_others(
    client: TssdkClient, device: FakeDevice, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(_: Event) -> None:
        raise RuntimeError("boom")

    events: list[Event] = []
    await client.subscribe("audiocontrol.mute", broken)
    await client.subscribe("audiocontrol.mute", events.append)
    await device.publish("audiocontrol.mute", True)
    await wait_for(lambda: events)
    assert "Error in event callback" in caplog.text


async def test_rejected_subscription(client: TssdkClient, device: FakeDevice) -> None:
    device.reject_subscribe.add("bad topic")
    with pytest.raises(TssdkApiError, match="invalid_uri"):
        await client.subscribe("bad topic", lambda _: None)
    assert "bad topic" not in client._callbacks  # noqa: SLF001


async def test_event_for_unknown_subscription_is_ignored(
    client: TssdkClient, device: FakeDevice
) -> None:
    await device.sockets[0].send_str('[36, 999999, 1, {}, ["x"]]')
    assert await client.get("device.name") == "Teufel STEREO M 2"


async def test_subscribe_before_connect(server: TestServer, device: FakeDevice) -> None:
    tssdk = TssdkClient(server.host, port=server.port, timeout=1.0)
    events: list[Event] = []
    await tssdk.subscribe("power.standby.state", events.append)
    assert not device.received
    await tssdk.connect()
    await device.publish("power.standby.state", "Standby")
    await wait_for(lambda: events)
    await tssdk.close()


async def test_disconnect_and_reconnect_renews_subscriptions(
    client: TssdkClient, device: FakeDevice
) -> None:
    events: list[Event] = []
    reasons: list[Exception | None] = []
    client.add_disconnect_callback(reasons.append)
    await client.subscribe("audiocontrol.volume", events.append)
    await client.disconnect()
    assert device.goodbye_received
    assert not client.connected
    assert reasons == [None]
    with pytest.raises(TssdkConnectionError, match="Not connected"):
        await client.get("device.name")
    await client.connect()
    await client.set("audiocontrol.volume", 60)
    await wait_for(lambda: events)
    assert events[-1].value == 60


async def test_renewal_failure_is_logged(
    client: TssdkClient, device: FakeDevice, caplog: pytest.LogCaptureFixture
) -> None:
    await client.subscribe("audiocontrol.volume", lambda _: None)
    await client.disconnect()
    device.reject_subscribe.add("audiocontrol.volume")
    await client.connect()
    assert "Could not renew subscription" in caplog.text


async def test_connect_after_failed_renewal_renews_the_rest(
    server: TestServer, device: FakeDevice
) -> None:
    tssdk = TssdkClient(server.host, port=server.port, timeout=0.3)
    await tssdk.connect()
    topics = ["audiocontrol.volume", "audiocontrol.mute", "device.name"]
    for topic in topics:
        await tssdk.subscribe(topic, lambda _: None)
    await tssdk.disconnect()
    device.subscriptions.clear()
    route = device.route
    dropped = False

    async def drop_first_subscribe(data: list[Any]) -> list[Any] | None:
        nonlocal dropped
        if data[0] == 32 and not dropped:
            dropped = True
            return None
        return await route(data)

    device.route = drop_first_subscribe  # type: ignore[method-assign]
    with pytest.raises(TssdkConnectionError):
        await tssdk.connect()
    device.route = route  # type: ignore[method-assign]
    await tssdk.connect()
    assert sorted(device.subscriptions.values()) == sorted(topics)
    await tssdk.close()


async def test_device_closes_connection(
    client: TssdkClient, device: FakeDevice
) -> None:
    reasons: list[Exception | None] = []
    remove = client.add_disconnect_callback(reasons.append)
    device.silent.add("slow")
    pending = asyncio.create_task(client.call("slow"))
    await asyncio.sleep(0.05)
    await device.sockets[0].close()
    with pytest.raises(TssdkConnectionError):
        await pending
    await wait_for(lambda: reasons)
    assert isinstance(reasons[0], TssdkConnectionError)
    assert not client.connected
    remove()
    assert not client._disconnect_callbacks  # noqa: SLF001


async def test_failing_disconnect_callback_is_logged(
    client: TssdkClient, device: FakeDevice, caplog: pytest.LogCaptureFixture
) -> None:
    def broken(_: Exception | None) -> None:
        raise RuntimeError("boom")

    client.add_disconnect_callback(broken)
    await device.sockets[0].close()
    await wait_for(lambda: not client.connected)
    await asyncio.sleep(0.05)
    assert "Error in disconnect callback" in caplog.text


@pytest.mark.usefixtures("client")
async def test_device_goodbye(device: FakeDevice) -> None:
    await device.sockets[0].send_str('[6, {}, "wamp.close.system_shutdown"]')
    await wait_for(lambda: any(m[0] == 6 for m in device.received))
    assert device.received[-1] == [6, {}, "wamp.close.goodbye_and_out"]


async def test_invalid_json_drops_connection(
    client: TssdkClient, device: FakeDevice
) -> None:
    await device.sockets[0].send_str("not json")
    await wait_for(lambda: not client.connected)


@pytest.mark.parametrize(
    "frame",
    ["{}", "[]", "[36]", "5", pytest.param("[" * 200000, id="deep-nesting")],
)
async def test_wrong_shaped_frame_drops_connection(
    client: TssdkClient, device: FakeDevice, frame: str
) -> None:
    reasons: list[Exception | None] = []
    client.add_disconnect_callback(reasons.append)
    await device.sockets[0].send_str(frame)
    await wait_for(lambda: not client.connected)
    await wait_for(lambda: reasons)
    assert isinstance(reasons[0], TssdkConnectionError)


async def test_abort_on_join(server: TestServer, device: FakeDevice) -> None:
    device.welcome = [3, {}, "wamp.error.no_such_realm"]
    tssdk = TssdkClient(server.host, port=server.port, timeout=1.0)
    with pytest.raises(TssdkConnectionError, match="no_such_realm"):
        await tssdk.connect()
    assert not tssdk.connected
    await tssdk.close()


async def test_unexpected_message_on_join(
    server: TestServer, device: FakeDevice
) -> None:
    device.welcome = [50, 1, {}]
    tssdk = TssdkClient(server.host, port=server.port, timeout=1.0)
    with pytest.raises(TssdkConnectionError, match="Unexpected"):
        await tssdk.connect()
    await tssdk.close()


async def test_no_welcome(server: TestServer, device: FakeDevice) -> None:
    async def never(_: list[Any]) -> None:
        return None

    device.route = never  # type: ignore[method-assign]
    tssdk = TssdkClient(server.host, port=server.port, timeout=0.2)
    with pytest.raises(TssdkConnectionError, match="WELCOME"):
        await tssdk.connect()
    await tssdk.close()


async def test_malformed_welcome(server: TestServer, device: FakeDevice) -> None:
    device.welcome = {"x": 1}  # type: ignore[assignment]
    tssdk = TssdkClient(server.host, port=server.port, timeout=1.0)
    with pytest.raises(TssdkConnectionError):
        await tssdk.connect()
    await tssdk.close()


async def test_closed_while_joining(server: TestServer, device: FakeDevice) -> None:
    async def close(_: list[Any]) -> None:
        await device.sockets[-1].close()

    device.route = close  # type: ignore[method-assign]
    tssdk = TssdkClient(server.host, port=server.port, timeout=1.0)
    with pytest.raises(TssdkConnectionError, match="closed while joining"):
        await tssdk.connect()
    await tssdk.close()


async def test_unreachable() -> None:
    tssdk = TssdkClient("127.0.0.1", port=unused_port(), timeout=1.0)
    with pytest.raises(TssdkConnectionError, match="Cannot connect"):
        await tssdk.connect()
    await tssdk.close()


async def test_connect_timeout_when_upgrade_never_answered() -> None:
    with socket.socket() as listener:
        listener.bind(("127.0.0.1", 0))
        listener.listen(1)
        tssdk = TssdkClient("127.0.0.1", port=listener.getsockname()[1], timeout=0.3)
        async with asyncio.timeout(2):
            with pytest.raises(TssdkConnectionError, match="Cannot connect.*timed out"):
                await tssdk.connect()
        await tssdk.close()


async def test_context_manager_failed_connect_closes_session() -> None:
    tssdk = TssdkClient("127.0.0.1", port=unused_port(), timeout=1.0)
    with pytest.raises(TssdkConnectionError):
        async with tssdk:
            pass  # pragma: no cover
    assert tssdk._session is None  # noqa: SLF001


async def test_context_manager(server: TestServer) -> None:
    async with TssdkClient(server.host, port=server.port) as tssdk:
        assert tssdk.url == f"ws://{server.host}:{server.port}"
        assert await tssdk.get("power.standby.state") == "Active"
    assert not tssdk.connected


async def test_external_session_is_not_closed(server: TestServer) -> None:
    import aiohttp

    async with aiohttp.ClientSession() as session:
        tssdk = TssdkClient(server.host, session, port=server.port)
        await tssdk.connect()
        await tssdk.close()
        assert not session.closed


async def test_disconnect_when_not_connected() -> None:
    tssdk = TssdkClient("127.0.0.1")
    await tssdk.disconnect()
    await tssdk.close()
