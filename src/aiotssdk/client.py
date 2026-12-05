"""Async client for the TSSDK WAMP API.

TSSDK devices run a WAMP v2 router on ``ws://<host>:8001`` (JSON serializer,
realm ``teufel``, no authentication). Every setting is a property ``X``:

* call ``X.get`` reads it,
* call ``X.set`` with the new value as the only positional argument writes it,
* topic ``X`` publishes the new value whenever it changes.

Actions are plain calls such as ``playback.pause``. The device does not answer
WebSocket pings, so the client sends none.
"""

from __future__ import annotations

import asyncio
from collections.abc import Awaitable, Callable
import contextlib
import itertools
import json
import logging
from types import TracebackType
from typing import Any, Self

import aiohttp

from .exceptions import TssdkConnectionError, TssdkError, api_error
from .models import CallResult, Event

_LOGGER = logging.getLogger(__name__)

DEFAULT_PORT = 8001
DEFAULT_REALM = "teufel"
DEFAULT_TIMEOUT = 10.0
GOODBYE_TIMEOUT = 1.0
SUBPROTOCOL = "wamp.2.json"

HELLO, WELCOME, ABORT, GOODBYE, ERROR = 1, 2, 3, 6, 8
SUBSCRIBE, SUBSCRIBED, UNSUBSCRIBE, UNSUBSCRIBED, EVENT = 32, 33, 34, 35, 36
CALL, RESULT = 48, 50

ROLES: dict[str, Any] = {"roles": {"caller": {}, "subscriber": {}}}

EventCallback = Callable[[Event], None]
DisconnectCallback = Callable[[Exception | None], None]


class TssdkClient:
    """Talk to one TSSDK device over its local WAMP API.

    Pass an existing :class:`aiohttp.ClientSession` (recommended), or use the
    client as an async context manager to let it manage its own session.

    Subscriptions are remembered: after a lost connection, call
    :meth:`connect` again and they are renewed.
    """

    def __init__(
        self,
        host: str,
        session: aiohttp.ClientSession | None = None,
        *,
        port: int = DEFAULT_PORT,
        realm: str = DEFAULT_REALM,
        timeout: float = DEFAULT_TIMEOUT,
    ) -> None:
        """Create a client for the device at ``host``."""
        self.host = host
        self.port = port
        self.realm = realm
        self._session = session
        self._owns_session = session is None
        self._timeout = timeout
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._reader: asyncio.Task[None] | None = None
        self._session_id: int | None = None
        self._ids = itertools.count(1)
        self._pending: dict[int, asyncio.Future[list[Any]]] = {}
        self._send_lock = asyncio.Lock()
        self._connect_lock = asyncio.Lock()
        self._callbacks: dict[str, list[EventCallback]] = {}
        self._subscription_ids: dict[str, int] = {}
        self._topics_by_id: dict[int, str] = {}
        self._disconnect_callbacks: list[DisconnectCallback] = []
        self._closing_ws: aiohttp.ClientWebSocketResponse | None = None
        self._goodbye: asyncio.Future[None] | None = None

    async def __aenter__(self) -> Self:
        """Connect and return the client."""
        try:
            await self.connect()
        except BaseException:
            await self.close()
            raise
        return self

    async def __aexit__(
        self,
        exc_type: type[BaseException] | None,
        exc: BaseException | None,
        traceback: TracebackType | None,
    ) -> None:
        """Disconnect and close the session if the client created it."""
        await self.close()

    @property
    def url(self) -> str:
        """The WebSocket URL of the device."""
        return f"ws://{self.host}:{self.port}"

    @property
    def connected(self) -> bool:
        """Whether a WAMP session is established."""
        return self._session_id is not None and self._ws is not None

    @property
    def session_id(self) -> int | None:
        """The WAMP session id, while connected."""
        return self._session_id

    def add_disconnect_callback(
        self, callback: DisconnectCallback
    ) -> Callable[[], None]:
        """Call ``callback`` when an established connection ends; returns a remover.

        The callback gets the error that ended the connection, or ``None`` when
        :meth:`disconnect` was called.
        """
        self._disconnect_callbacks.append(callback)
        return lambda: self._disconnect_callbacks.remove(callback)

    async def connect(self) -> None:
        """Open the WebSocket, join the realm and renew all subscriptions.

        When already connected, only subscriptions that are missing are renewed.
        """
        async with self._connect_lock:
            if not self.connected:
                if self._session is None:
                    self._session = aiohttp.ClientSession()
                try:
                    async with asyncio.timeout(self._timeout):
                        ws = await self._session.ws_connect(
                            self.url,
                            protocols=(SUBPROTOCOL,),
                            heartbeat=None,
                            timeout=aiohttp.ClientWSTimeout(ws_close=self._timeout),
                        )
                except (aiohttp.ClientError, OSError, TimeoutError) as err:
                    raise TssdkConnectionError(
                        f"Cannot connect to {self.url}: {err}"
                    ) from err
                try:
                    session_id = await self._join(ws)
                except BaseException:
                    await ws.close()
                    raise
                self._ws = ws
                self._session_id = session_id
                self._reader = asyncio.create_task(
                    self._read(ws), name=f"aiotssdk {self.host}"
                )
            topics = [t for t in self._callbacks if t not in self._subscription_ids]
        for topic in topics:
            try:
                await self._subscribe(topic)
            except TssdkConnectionError:
                raise
            except TssdkError as err:
                _LOGGER.warning("Could not renew subscription to %s: %s", topic, err)

    async def _join(self, ws: aiohttp.ClientWebSocketResponse) -> int:
        await ws.send_str(json.dumps([HELLO, self.realm, ROLES]))
        try:
            msg = await ws.receive(timeout=self._timeout)
        except TimeoutError as err:
            raise TssdkConnectionError("No WELCOME from the device") from err
        if msg.type is not aiohttp.WSMsgType.TEXT:
            raise TssdkConnectionError(f"Session closed while joining: {msg.type.name}")
        try:
            data = json.loads(msg.data)
            if data[0] == WELCOME:
                return int(data[1])
            if data[0] == ABORT:
                raise TssdkConnectionError(f"Device refused the session: {data[2]}")
        except (ValueError, LookupError, TypeError) as err:
            raise TssdkConnectionError(f"Invalid answer while joining: {err}") from err
        raise TssdkConnectionError(f"Unexpected message while joining: {data!r}")

    async def disconnect(self) -> None:
        """Leave the session and close the WebSocket; subscriptions are kept."""
        ws, reader = self._ws, self._reader
        if ws is None:
            return
        self._closing_ws = ws
        self._goodbye = asyncio.get_running_loop().create_future()
        with contextlib.suppress(TssdkError, TimeoutError):
            await self._send([GOODBYE, {}, "wamp.close.system_shutdown"])
            async with asyncio.timeout(min(self._timeout, GOODBYE_TIMEOUT)):
                await asyncio.shield(self._goodbye)
        await ws.close()
        if reader is not None:
            await reader

    async def close(self) -> None:
        """Disconnect and close the session if the client created it."""
        await self.disconnect()
        if self._owns_session and self._session is not None:
            await self._session.close()
            self._session = None

    async def call(self, procedure: str, *args: Any, **kwargs: Any) -> CallResult:
        """Call ``procedure`` and return its results.

        Raises :class:`TssdkApiError` (or a subclass) when the device answers
        with an error, and :class:`TssdkConnectionError` when not connected,
        the connection drops or the device does not answer in time.
        """
        msg: list[Any] = [CALL, 0, {}, procedure]
        if args or kwargs:
            msg.append(list(args))
        if kwargs:
            msg.append(kwargs)
        data = await self._request(msg)
        return CallResult(
            list(data[3]) if len(data) > 3 else [],
            dict(data[4]) if len(data) > 4 else {},
        )

    async def get(self, name: str) -> Any:
        """Read property ``name`` (calls ``<name>.get``)."""
        return (await self.call(f"{name}.get")).value

    async def set(self, name: str, value: Any) -> None:
        """Write property ``name`` (calls ``<name>.set`` with ``value``)."""
        await self.call(f"{name}.set", value)

    async def subscribe(
        self, topic: str, callback: EventCallback
    ) -> Callable[[], Awaitable[None]]:
        """Call ``callback`` with every event on ``topic``; returns an async remover.

        Topics must match exactly (property events use the property name).
        When not connected, the subscription is made on the next :meth:`connect`.
        """
        callbacks = self._callbacks.setdefault(topic, [])
        callbacks.append(callback)
        if self.connected and topic not in self._subscription_ids:
            try:
                await self._subscribe(topic)
            except BaseException:
                callbacks.remove(callback)
                if not callbacks:
                    del self._callbacks[topic]
                raise

        async def remove() -> None:
            await self._unsubscribe(topic, callback)

        return remove

    async def _subscribe(self, topic: str) -> None:
        data = await self._request([SUBSCRIBE, 0, {}, topic])
        sub_id = int(data[2])
        self._subscription_ids[topic] = sub_id
        self._topics_by_id[sub_id] = topic

    async def _unsubscribe(self, topic: str, callback: EventCallback) -> None:
        callbacks = self._callbacks.get(topic, [])
        if callback in callbacks:
            callbacks.remove(callback)
        if callbacks:
            return
        self._callbacks.pop(topic, None)
        sub_id = self._subscription_ids.pop(topic, None)
        if sub_id is None:
            return
        self._topics_by_id.pop(sub_id, None)
        if self.connected:
            with contextlib.suppress(TssdkError):
                await self._request([UNSUBSCRIBE, 0, sub_id])

    async def _request(self, msg: list[Any]) -> list[Any]:
        if not self.connected:
            raise TssdkConnectionError("Not connected")
        request_id = next(self._ids)
        msg[1] = request_id
        future: asyncio.Future[list[Any]] = asyncio.get_running_loop().create_future()
        self._pending[request_id] = future
        try:
            await self._send(msg)
            async with asyncio.timeout(self._timeout):
                return await future
        except TimeoutError as err:
            raise TssdkConnectionError(f"No answer to {msg[2:]!r}") from err
        finally:
            self._pending.pop(request_id, None)

    async def _send(self, msg: list[Any]) -> None:
        if self._ws is None:
            raise TssdkConnectionError("Not connected")
        try:
            async with self._send_lock:
                await self._ws.send_str(json.dumps(msg))
        except (aiohttp.ClientError, ConnectionError) as err:
            raise TssdkConnectionError(f"Send failed: {err}") from err

    async def _read(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        error: Exception | None = None
        try:
            async for msg in ws:
                if msg.type is aiohttp.WSMsgType.TEXT:
                    self._dispatch(json.loads(msg.data))
                elif msg.type is aiohttp.WSMsgType.ERROR:
                    error = TssdkConnectionError(f"WebSocket error: {ws.exception()}")
                    break
            else:
                if ws is not self._closing_ws:
                    error = TssdkConnectionError("Connection closed by the device")
        except (aiohttp.ClientError, LookupError, TypeError, ValueError) as err:
            error = TssdkConnectionError(f"Connection lost: {err}")
        finally:
            self._connection_lost(error or TssdkConnectionError("Connection closed"))
            if not ws.closed:
                await ws.close()
            self._notify_disconnect(error)

    def _dispatch(self, data: list[Any]) -> None:
        kind = data[0]
        if kind == EVENT:
            topic = self._topics_by_id.get(data[1])
            if topic is None:
                return
            event = Event(
                topic,
                list(data[4]) if len(data) > 4 else [],
                dict(data[5]) if len(data) > 5 else {},
            )
            for callback in list(self._callbacks.get(topic, [])):
                try:
                    callback(event)
                except Exception:
                    _LOGGER.exception("Error in event callback for %s", topic)
        elif kind in (RESULT, SUBSCRIBED, UNSUBSCRIBED):
            self._resolve(data[1], data)
        elif kind == ERROR:
            future = self._pending.get(data[2])
            if future is not None and not future.done():
                future.set_exception(
                    api_error(
                        data[4],
                        list(data[5]) if len(data) > 5 else None,
                        dict(data[6]) if len(data) > 6 else None,
                    )
                )
        elif kind == GOODBYE:
            if self._goodbye is not None and not self._goodbye.done():
                self._goodbye.set_result(None)
            elif self._ws is not None:
                task = asyncio.ensure_future(
                    self._send([GOODBYE, {}, "wamp.close.goodbye_and_out"])
                )
                task.add_done_callback(lambda t: t.exception())

    def _resolve(self, request_id: int, data: list[Any]) -> None:
        future = self._pending.get(request_id)
        if future is not None and not future.done():
            future.set_result(data)

    def _connection_lost(self, error: Exception) -> None:
        self._ws = None
        self._session_id = None
        self._reader = None
        self._subscription_ids.clear()
        self._topics_by_id.clear()
        for future in self._pending.values():
            if not future.done():
                future.set_exception(error)
        self._pending.clear()

    def _notify_disconnect(self, error: Exception | None) -> None:
        for callback in list(self._disconnect_callbacks):
            try:
                callback(error)
            except Exception:
                _LOGGER.exception("Error in disconnect callback")
