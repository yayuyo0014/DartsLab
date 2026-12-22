"""Bridge one persistent asyncio thread and the Qt main thread via signals."""
import asyncio
import threading

from PySide6.QtCore import QObject, Signal, Slot

from .provider import BleProvider


class BluetoothController(QObject):
    devices_found = Signal(object)
    status_changed = Signal(str, str)
    input_received = Signal(object)
    error = Signal(str)
    busy_changed = Signal(bool)
    stopped = Signal()

    def __init__(self, parent=None):
        super().__init__(parent)
        self._loop = asyncio.new_event_loop()
        self._provider = BleProvider(self.input_received.emit, self.status_changed.emit)
        self._busy = False
        self._closing = False
        self._future = None
        self._thread = threading.Thread(target=self._run_loop, name="DartsLab-BLE", daemon=True)
        self.busy_changed.connect(self.set_busy)
        self._thread.start()

    def _run_loop(self):
        asyncio.set_event_loop(self._loop)
        try:
            self._loop.run_forever()
        finally:
            tasks = asyncio.all_tasks(self._loop)
            for task in tasks:
                task.cancel()
            if tasks:
                self._loop.run_until_complete(asyncio.gather(*tasks, return_exceptions=True))
            self._loop.run_until_complete(self._loop.shutdown_asyncgens())
            self._loop.close()
            self.stopped.emit()

    def _submit(self, operation, *args):
        if self._busy or self._closing:
            return
        self._busy = True
        self.busy_changed.emit(True)
        self._future = asyncio.run_coroutine_threadsafe(self._execute(operation, *args), self._loop)

    async def _execute(self, operation, *args):
        try:
            if operation == "scan":
                self.devices_found.emit(await self._provider.scan())
            elif operation == "connect":
                await self._provider.connect(*args)
            elif operation == "disconnect":
                await self._provider.disconnect()
        except asyncio.CancelledError:
            raise
        except Exception as exc:
            self.error.emit(f"{type(exc).__name__}: {exc}")
        finally:
            self.busy_changed.emit(False)

    @Slot()
    def scan(self):
        self._submit("scan")

    @Slot(str)
    def connect(self, address):
        self._submit("connect", address)

    @Slot()
    def disconnect(self):
        self._submit("disconnect")

    @Slot(bool)
    def set_busy(self, busy):
        # Queued to the controller on the Qt main thread.
        self._busy = busy

    @Slot()
    def shutdown(self):
        if self._closing:
            return
        self._closing = True
        asyncio.run_coroutine_threadsafe(self._shutdown(), self._loop)

    async def _shutdown(self):
        try:
            # Cancel outstanding scan/connect, allowing cleanup before disconnect.
            others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
            for task in others:
                task.cancel()
            if others:
                await asyncio.gather(*others, return_exceptions=True)
            await asyncio.wait_for(self._provider.disconnect(), timeout=5)
        except Exception:
            pass
        finally:
            self._loop.call_soon(self._loop.stop)
