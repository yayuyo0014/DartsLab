"""BLE adapter: all asynchronous operations live on a single event loop."""
import asyncio
from dataclasses import dataclass
from datetime import datetime, timezone
from time import perf_counter_ns
from typing import Callable

from app.core.events import InputEvent, NOTIFY_UUID, decode_notification


@dataclass(frozen=True)
class DeviceInfo:
    address: str
    name: str


class BleProvider:
    def __init__(
        self,
        on_event: Callable[[InputEvent], None],
        on_status: Callable[[str, str], None],
        *,
        scanner=None,
        client_factory=None,
    ):
        self.on_event = on_event
        self.on_status = on_status
        self._scanner = scanner
        self._client_factory = client_factory
        self._devices = {}
        self._client = None
        self._loop = None

    async def scan(self, timeout: float = 8.0) -> list[DeviceInfo]:
        if self._client is not None:
            raise RuntimeError("接続を解除してから検索してください")
        if self._scanner is None:
            from bleak import BleakScanner
            self._scanner = BleakScanner
        devices = await self._scanner.discover(timeout=timeout)
        self._devices = {d.address: d for d in devices}
        found = [DeviceInfo(d.address, d.name or "名称不明") for d in devices]
        return sorted(found, key=lambda d: ("DARTSLIVE" not in d.name.upper(), d.name.casefold(), d.address))

    async def connect(self, address: str) -> None:
        if self._client is not None:
            raise RuntimeError("既に接続中です")
        device = self._devices.get(address)
        if device is None:
            raise RuntimeError("先に機器を検索してください")
        if self._client_factory is None:
            from bleak import BleakClient
            self._client_factory = BleakClient
        self._loop = asyncio.get_running_loop()
        self.on_status("connecting", "接続中")
        client = None
        try:
            client = self._client_factory(device, disconnected_callback=self._on_disconnect)
            self._client = client
            await client.connect()
            await client.start_notify(NOTIFY_UUID, lambda sender, data: self._notification(client, sender, data))
            if self._client is not client or not client.is_connected:
                raise RuntimeError("通知購読中に接続が切断されました")
        except (Exception, asyncio.CancelledError):
            if self._client is client:
                self._client = None
            if client is not None:
                try:
                    await client.disconnect()
                except Exception:
                    pass
            self.on_status("disconnected", "接続できませんでした")
            raise
        self.on_status("connected", device.name or address)

    def _notification(self, client, _sender, data: bytearray) -> None:
        # Capture at callback entry, before decoding, signals, or rendering.
        clock = perf_counter_ns()
        wall = datetime.now(timezone.utc)
        if self._client is client:
            self.on_event(decode_notification(data, source="ble", received_at=wall, monotonic_ns=clock))

    def _on_disconnect(self, client) -> None:
        loop = self._loop
        if loop is not None and not loop.is_closed():
            try:
                loop.call_soon_threadsafe(self._handle_disconnect, client)
            except RuntimeError:
                pass  # Event loop already shutting down.

    def _handle_disconnect(self, client) -> None:
        if self._client is client:
            self._client = None
            self.on_status("disconnected", "通信が切断されました")

    async def disconnect(self) -> None:
        client = self._client
        if client is not None:
            try:
                await client.disconnect()
            except Exception:
                if not client.is_connected and self._client is client:
                    self._client = None
                    self.on_status("disconnected", "切断しました")
                raise
            else:
                if self._client is client:
                    self._client = None
                    self.on_status("disconnected", "切断しました")
        else:
            self.on_status("disconnected", "未接続")
