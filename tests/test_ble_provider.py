import asyncio
import unittest
from dataclasses import dataclass

from app.bluetooth.provider import BleProvider
from app.core.events import EventKind, NOTIFY_UUID


@dataclass
class FakeDevice:
    address: str
    name: str | None


class FakeScanner:
    @staticmethod
    async def discover(timeout):
        return [FakeDevice("test-2", None), FakeDevice("test-1", "DARTSLIVE HOME")]


class FakeClient:
    def __init__(self, device, disconnected_callback):
        self.device = device
        self.disconnected_callback = disconnected_callback
        self.is_connected = False
        self.callback = None
        self.uuid = None

    async def connect(self):
        self.is_connected = True

    async def start_notify(self, uuid, callback):
        self.uuid = uuid
        self.callback = callback

    async def disconnect(self):
        self.is_connected = False
        self.disconnected_callback(self)

    def lose_connection(self):
        self.is_connected = False
        self.disconnected_callback(self)


class FailingClient(FakeClient):
    async def start_notify(self, uuid, callback):
        raise RuntimeError("simulated error")


class BleProviderTests(unittest.IsolatedAsyncioTestCase):
    async def test_scan_connect_events_disconnect(self):
        events, states, clients = [], [], []

        def factory(*args, **kwargs):
            client = FakeClient(*args, **kwargs)
            clients.append(client)
            return client

        provider = BleProvider(events.append, lambda *state: states.append(state), scanner=FakeScanner, client_factory=factory)
        found = await provider.scan()
        self.assertEqual(found[0].name, "DARTSLIVE HOME")
        self.assertEqual(found[1].name, "名称不明")
        await provider.connect(found[0].address)
        self.assertEqual(states[-1][0], "connected")
        self.assertEqual(clients[0].uuid, NOTIFY_UUID)
        clients[0].callback(None, bytearray.fromhex("a20352004c"))
        clients[0].callback(None, bytearray.fromhex("a20352004c"))
        self.assertEqual([e.kind for e in events], [EventKind.HIT, EventKind.HIT])
        self.assertEqual(events[0].source, "ble")
        with self.assertRaises(RuntimeError):
            await provider.scan()
        await provider.disconnect()
        await asyncio.sleep(0)
        self.assertEqual(states[-1][0], "disconnected")
        self.assertFalse(clients[0].is_connected)
        clients[0].callback(None, bytearray.fromhex("a20352004c"))
        self.assertEqual(len(events), 2)


    async def test_unexpected_disconnect_and_reconnect(self):
        states, clients = [], []
        def factory(*args, **kwargs):
            client = FakeClient(*args, **kwargs)
            clients.append(client)
            return client
        p = BleProvider(lambda _: None, lambda *s: states.append(s), scanner=FakeScanner, client_factory=factory)
        await p.scan()
        await p.connect("test-1")
        clients[0].lose_connection()
        await asyncio.sleep(0)
        self.assertEqual(states[-1][0], "disconnected")
        await p.connect("test-1")
        # A stale callback from the first client must not alter the new connection.
        clients[0].lose_connection()
        await asyncio.sleep(0)
        self.assertEqual(states[-1][0], "connected")
        await p.disconnect()

    async def test_client_constructor_failure(self):
        states = []
        def factory(*args, **kwargs):
            raise RuntimeError("simulated constructor error")
        p = BleProvider(lambda _: None, lambda *s: states.append(s), scanner=FakeScanner, client_factory=factory)
        await p.scan()
        with self.assertRaises(RuntimeError):
            await p.connect("test-1")
        self.assertEqual(states[-1][0], "disconnected")
        self.assertTrue(await p.scan())

    async def test_connect_failure_and_missing_device(self):
        states = []
        p = BleProvider(lambda _: None, lambda *s: states.append(s), scanner=FakeScanner, client_factory=FailingClient)
        with self.assertRaises(RuntimeError):
            await p.connect("test-1")
        await p.scan()
        with self.assertRaises(RuntimeError):
            await p.connect("test-1")
        self.assertEqual(states[-1][0], "disconnected")
        self.assertTrue(await p.scan())


if __name__ == "__main__":
    unittest.main()
