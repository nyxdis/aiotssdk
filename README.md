# aiotssdk

[![CI](https://github.com/nyxdis/aiotssdk/actions/workflows/ci.yml/badge.svg)](https://github.com/nyxdis/aiotssdk/actions/workflows/ci.yml)
[![OpenSSF Scorecard](https://api.scorecard.dev/projects/github.com/nyxdis/aiotssdk/badge)](https://scorecard.dev/viewer/?uri=github.com/nyxdis/aiotssdk)
[![PyPI](https://img.shields.io/pypi/v/aiotssdk)](https://pypi.org/project/aiotssdk/)

Async Python client for the local network API of Teufel audio devices with the
**TSSDK** firmware, such as the Teufel STEREO M 2.

These devices run a [WAMP](https://wamp-proto.org/) router on port 8001
(WebSocket, JSON, realm `teufel`) that needs no login: anyone on the local network
can talk to them. Older Teufel streaming devices (Cinebar Pro 2, Motiv Home) use a
different API; see [aiostreamsdk](https://github.com/nyxdis/aiostreamsdk) for those.

This is an unofficial project, not affiliated with or endorsed by Teufel. It was
tested against a Teufel STEREO M 2 (firmware 1.5.1). Known procedures, value types
and quirks are collected in [docs/protocol.md](docs/protocol.md).

## Install

```bash
pip install aiotssdk
```

Requires Python 3.12+ and aiohttp.

## Usage

```python
import asyncio

from aiotssdk import TssdkClient, TssdkNotAllowedError, discover


async def main() -> None:
    # Find devices on the network (UDP broadcast), or identify one by address
    for device in await discover():
        print(device.host, device.name, device.model_name, device.firmware_version)

    async with TssdkClient("192.168.1.50") as tssdk:
        # Properties: X.get / X.set / topic X
        print(await tssdk.get("audiocontrol.volume"))  # 31
        await tssdk.set("audiocontrol.volume", 35)
        print(await tssdk.get("audiocontrol.eq.graphic.bands"))

        # Actions are plain calls
        await tssdk.call("power.standby.leave")
        try:
            await tssdk.call("playback.seek", 60)
        except TssdkNotAllowedError:
            print("seeking is not possible for this source")

        # Follow changes (exact topic names only)
        await tssdk.subscribe(
            "audiocontrol.volume", lambda event: print("volume", event.value)
        )
        tssdk.add_disconnect_callback(lambda err: print("disconnected", err))
        await asyncio.sleep(60)


asyncio.run(main())
```

After a lost connection, call `connect()` again: subscriptions are renewed
automatically. The device does not answer WebSocket pings, so the client sends
none; poll a cheap property now and then if you need to notice a dead connection.

## Errors

| Exception | When |
|---|---|
| `TssdkConnectionError` | cannot connect, connection lost, no answer in time |
| `TssdkNoSuchProcedureError` | the device does not offer the procedure |
| `TssdkInvalidArgumentError` | the arguments were rejected |
| `TssdkNotAllowedError` | not possible in the current state (e.g. seeking AirPlay) |
| `TssdkApiError` | any other WAMP error; `.error` holds the URI |

## Development

```bash
uv sync
uv run pytest
uv run ruff check . && uv run ruff format --check . && uv run mypy
```

## License

MIT
