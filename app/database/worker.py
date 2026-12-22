"""FIFO command queue. Only the worker thread touches the SQLite connection."""
from contextlib import ExitStack
from pathlib import Path
from queue import Queue

from PySide6.QtCore import QLockFile, QThread, Signal

from app.core.rounds import RoundUpdate
from app.games.count_up import GameUpdate
from .games import GameStore
from .store import SessionStore, open_database, utc

PAGE_SIZE = 50


class DatabaseWorker(QThread):
    ready = Signal()
    failed = Signal(str)
    history_loaded = Signal(int, object)
    history_failed = Signal(str)
    results_loaded = Signal(object)
    game_failed = Signal(str)

    def __init__(self, path: Path, parent=None):
        super().__init__(parent)
        self.path = path
        self.game_path = path.with_name("games.sqlite3" if path.name == "diagnostics.sqlite3"
                                        else f"{path.stem}-games.sqlite3")
        self.game_error = None
        self.started_utc = utc()
        self._commands = Queue()
        self.error = None

    def save(self, change: RoundUpdate):
        if self.error is None:
            self._commands.put(change)

    def save_game(self, update: GameUpdate):
        if not self.error and not self.game_error:
            self._commands.put(update)

    def request_results(self):
        if not self.error and not self.game_error:
            self._commands.put("results")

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
                    with ExitStack() as stack:
                        self._process(SessionStore(db, self.started_utc), stack)
            finally:
                lock.unlock()
        except Exception as exc:
            # Do not commit later snapshots that reference a missing input.
            self.error = str(exc)
            self.failed.emit(self.error)

    def _process(self, store, stack):
        games = None
        self.ready.emit()
        while True:
            command = self._commands.get()
            if command is None:
                store.finish()
                return
            if isinstance(command, RoundUpdate):
                store.save(command)
            elif isinstance(command, GameUpdate) or command == "results":
                if self.game_error:
                    continue
                try:
                    if games is None:
                        db = stack.enter_context(open_database(self.game_path, games=True))
                        games = GameStore(db)
                    if command == "results":
                        self.results_loaded.emit([tuple(row) for row in games.recent()])
                    else:
                        games.save(command)
                except Exception as exc:
                    self.game_error = str(exc)
                    self.game_failed.emit(self.game_error)
            else:
                threshold, offset = command
                try:
                    rows = store.history(threshold, offset, PAGE_SIZE + 1)
                except Exception as exc:
                    self.history_failed.emit(str(exc))
                else:
                    self.history_loaded.emit(offset, rows)
