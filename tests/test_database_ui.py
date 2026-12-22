"""Qt worker, shutdown, crash recovery and saved-history integration tests."""
from contextlib import closing
import os
from pathlib import Path
import sqlite3
import subprocess
import sys
import tempfile
from threading import Event
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QSettings
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
except ImportError:
    QApplication = None

if QApplication is not None:
    from app.database.store import SessionStore
    from app.ui.main_window import MainWindow


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class StorageUiTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "diagnostics.sqlite3"
        self.settings = QSettings(f"{folder.name}/preferences.ini", QSettings.Format.IniFormat)

    def wait_for(self, condition):
        for _ in range(500):
            QTest.qWait(10)
            if condition():
                return
        self.fail("Qt operation timed out")

    def launch(self):
        window = MainWindow(settings=self.settings, database_path=self.path)
        self.addCleanup(self.stop, window)
        window.show()
        self.wait_for(lambda: window.saved.isEnabled() or "保存失敗" in window.db_status.text())
        return window

    def stop(self, window):
        window.close()
        self.wait_for(lambda: window._stopped and window.database.isFinished())
        if window.isVisible():
            window.close()

    def test_immediate_close_and_history_on_restart(self):
        first = self.launch()
        first.sim_buttons[2].click()
        first.sim_change.click()
        first.rounds.miss.click()
        first.clear.click()
        self.stop(first)
        second = self.launch()
        self.assertEqual(second.rounds.engine.number, 1)
        self.assertFalse(second.rounds.engine.current.throws)
        second.saved.click()
        self.wait_for(lambda: second.history.table.rowCount() == 2)
        table = second.history.table
        self.assertEqual(table.item(0, 1).text(), "未完了")
        self.assertIn("手動", table.item(0, 6).text())
        self.assertIn("模擬", table.item(1, 6).text())
        self.assertEqual(table.item(1, 4).text(), "60")
        self.assertEqual(table.item(1, 3).text(), "不明")
        table.setCurrentCell(1, 0)
        self.assertIn("順序不明", second.history.detail.text())

    def test_crashed_process_keeps_commits_without_resuming_its_clock(self):
        # Exit from the child without closeEvent, cleanup handlers or lock removal.
        script = """
import os, sys
from pathlib import Path
from PySide6.QtCore import QCoreApplication
from app.core.events import simulate
from app.core.rounds import RoundEngine, SECOND
from app.database.worker import DatabaseWorker
app = QCoreApplication([])
worker = DatabaseWorker(Path(sys.argv[1]))
worker.history_loaded.connect(lambda offset, rows: os._exit(23 if rows[0].turn.score == 60 else 1))
worker.failed.connect(lambda error: os._exit(2))
worker.start()
RoundEngine(on_update=worker.save).accept(simulate(80))
worker.request_history(10 * SECOND)
app.exec()
"""
        result = subprocess.run([sys.executable, "-c", script, str(self.path)],
                                cwd=Path(__file__).resolve().parents[1], timeout=15)
        self.assertEqual(result.returncode, 23)
        window = self.launch()
        self.assertTrue(window.saved.isEnabled(), window.db_status.text())
        window.sim_buttons[0].click()
        self.stop(window)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT status,ended_utc FROM sessions WHERE status='interrupted'").fetchall(),
                             [("interrupted", None)])
            self.assertEqual(db.execute("SELECT count(DISTINCT session_id) FROM throws").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT count(interval_ns) FROM throws").fetchone()[0], 0)

    def test_slow_writer_does_not_block_gui_or_lose_queued_changes(self):
        entered, release = Event(), Event()
        original = SessionStore.save

        def slow(store, change):
            entered.set()
            if not release.wait(3):
                raise TimeoutError("Writer blocked the GUI")
            original(store, change)

        with patch.object(SessionStore, "save", slow):
            window = self.launch()
            try:
                window.sim_hit.click()
                self.wait_for(entered.is_set)
                window.sim_hit.click()
                window.sim_hit.click()
                window.rounds.change.click()
                self.assertEqual(window.rounds.engine.number, 2)
                self.assertIsNone(window.database.error)
            finally:
                release.set()
            self.stop(window)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM throws").fetchone()[0], 3)
            self.assertEqual(db.execute("SELECT status FROM sessions").fetchone()[0], "closed")

    def test_write_failure_visible_and_input_still_works(self):
        window = self.launch()
        with closing(sqlite3.connect(self.path)) as db:
            db.execute("""CREATE TRIGGER fail BEFORE INSERT ON throws BEGIN
                          SELECT RAISE(ABORT, 'test disk failure'); END""")
        window.sim_hit.click()
        self.wait_for(lambda: "保存失敗" in window.db_status.text())
        self.assertIn("test disk failure", window.db_status.text())
        self.assertFalse(window.saved.isEnabled())
        window.sim_hit.click()
        self.assertEqual(window.rounds.engine.current.score, 100)
        self.stop(window)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM input_events").fetchone()[0], 0)

    def test_second_window_cannot_interrupt_live_session(self):
        first = self.launch()
        second = self.launch()
        self.assertIn("保存失敗", second.db_status.text())
        self.stop(second)
        self.stop(first)
        with closing(sqlite3.connect(self.path)) as db:
            self.assertEqual(db.execute("SELECT status FROM sessions").fetchall(), [("closed",)])

    def test_shutdown_error_keeps_warning_visible_until_acknowledged(self):
        window = self.launch()
        with patch.object(SessionStore, "finish", side_effect=sqlite3.OperationalError("finish failed")):
            window.close()
            self.wait_for(lambda: window._stopped)
        self.assertTrue(window.isVisible())
        self.assertIn("finish failed", window.db_status.text())
        window.close()
        self.assertFalse(window.isVisible())
