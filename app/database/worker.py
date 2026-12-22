"""FIFO command queue. Only the worker thread touches the SQLite connection."""
from pathlib import Path
from queue import Queue

from PySide6.QtCore import QLockFile, QThread, Signal

from app.core.rounds import RoundUpdate
from .store import SessionStore, open_database, utc

PAGE_SIZE = 50


class DatabaseWorker(QThread):
    ready = Signal()
    failed = Signal(str)
    history_loaded = Signal(int, object)
    history_failed = Signal(str)

    def __init__(self, path: Path, parent=None):
        super().__init__(parent)
        self.path = path
        self.started_utc = utc()
        self._commands = Queue()
        self.error = None

    def save(self, change: RoundUpdate):
        if self.error is None:
            self._commands.put(change)

    def request_history(self, threshold_ns, offset=0):
        self._commands.put((threshold_ns, offset))

    def shutdown(self):
        # All previously queued writes must commit before marking the session closed.
        self._commands.put(None)

    def run(self):
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            lock = QLockFile(str(self.path) + ".lock")
            lock.setStaleLockTime(0)  # Recover dead owners, never evict a long-running session.
            if not lock.tryLock(0):
                raise RuntimeError("DBをロックできません。別のDartsLabの起動や書込権限を確認してください。")
            try:
                with open_database(self.path) as db:
                    self._process(SessionStore(db, self.started_utc))
            finally:
                lock.unlock()
        except Exception as exc:
            # Do not commit later snapshots that reference a missing input.
            self.error = str(exc)
            self.failed.emit(self.error)

    def _process(self, store):
        self.ready.emit()
        while True:
            command = self._commands.get()
            if command is None:
                store.finish()
                return
            if isinstance(command, RoundUpdate):
                store.save(command)
            else:
                threshold, offset = command
                try:
                    rows = store.history(threshold, offset, PAGE_SIZE + 1)
                except Exception as exc:
                    self.history_failed.emit(str(exc))
                else:
                    self.history_loaded.emit(offset, rows)
