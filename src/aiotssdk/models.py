"""Data types returned by aiotssdk."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any


@dataclass(frozen=True, slots=True)
class CallResult:
    """Positional and keyword results of a WAMP call."""

    args: list[Any] = field(default_factory=list)
    kwargs: dict[str, Any] = field(default_factory=dict)

    @property
    def value(self) -> Any:
        """The first positional result, or ``None``."""
        return self.args[0] if self.args else None


@dataclass(frozen=True, slots=True)
class Event:
    """An event published on a topic, e.g. a property change."""

    topic: str
    args: list[Any] = field(default_factory=list)
    kwargs: dict[str, Any] = field(default_factory=dict)

    @property
    def value(self) -> Any:
        """The first positional payload (the new property value), or ``None``."""
        return self.args[0] if self.args else None


@dataclass(frozen=True, slots=True)
class DeviceInfo:
    """A device's answer to a UDP discovery request."""

    host: str
    device_id: str
    name: str | None = None
    model_id: int | None = None
    model_name: str | None = None
    product_name: str | None = None
    color_id: int | None = None
    color_name: str | None = None
    firmware_version: str | None = None
    mac_address: str | None = None
    wamp_port: int | None = None

    @classmethod
    def from_response(cls, host: str, data: dict[str, Any]) -> DeviceInfo:
        """Build from a discovery response; raises ``KeyError`` without a deviceId."""
        return cls(
            host=host,
            device_id=str(data["deviceId"]),
            name=data.get("deviceName"),
            model_id=data.get("modelId"),
            model_name=data.get("modelName"),
            product_name=data.get("productName"),
            color_id=data.get("colorId"),
            color_name=data.get("colorName"),
            firmware_version=data.get("firmwareVersion"),
            mac_address=data.get("macAddress"),
            wamp_port=data.get("wampPort"),
        )
