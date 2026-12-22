"""Exercise actual Qt navigation, routing and game saves with temporary files."""
from contextlib import closing
import os
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QSettings, Qt, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QDialogButtonBox, QMessageBox
except ImportError:
    QApplication = None

if QApplication is not None:
    from app.core.events import decode_notification
    from app.ui.main_window import MainWindow


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class GameUiTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.settings = QSettings(f"{folder.name}/prefs.ini", QSettings.Format.IniFormat)
        self.window = self.launch()

    def launch(self):
        w = MainWindow(settings=self.settings)
        self.addCleanup(self.stop, w)
        w.show_home()
        w.show()
        self.wait(lambda: w.saved.isEnabled() or w.database.error)
        self.assertIsNone(w.database.error)
        return w

    def wait(self, condition):
        for _ in range(500):
            QTest.qWait(10)
            if condition():
                return
        self.fail("Timed out waiting for Qt")

    def stop(self, w):
        w.close()
        self.wait(lambda: w._stopped and w.database.isFinished())
        self.assertIsNone(w.database.game_error)
        self.assertIsNone(w.database.error)

    def test_simulate_result_edit_retry_and_abort(self):
        w = self.window
        self.assertIs(w.pages.currentWidget(), w.home)
        self.assertEqual(w.home.rounds.value(), 8)
        w.home.rounds.setValue(1)
        w.home.play.click()
        p = w.play
        self.assertTrue(p.sim.isVisible())
        p.choice.setCurrentIndex(p.choice.findData(80))
        for _ in range(2):
            p.sim_hit.click()
        p.miss.click()
        self.assertEqual(p.total.text(), "120")
        p.change.click()
        self.assertIn("最終", p.caption.text())
        self.assertTrue(p.retry.isVisible())

        def correct():
            dialog = self.app.activeModalWidget()
            self.assertEqual(dialog.number.count(), 1)
            choice = dialog.rows[0][1]
            choice.setCurrentIndex(choice.findData(82))
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()

        QTimer.singleShot(0, correct)
        p.edit.click()
        self.assertEqual(p.total.text(), "110")
        self.assertEqual(p.values[1].text(), "33.3%")
        self.assertEqual(p.values[2].text(), "110.0")
        p.undo.click()
        self.assertFalse(p.retry.isVisible())
        p.miss.click()
        p.change.click()
        previous = p.game.id
        p.retry.click()
        self.assertNotEqual(p.game.id, previous)
        self.assertEqual(p.total.text(), "0")
        p.miss.click()
        with patch.object(QMessageBox, "question", return_value=QMessageBox.StandardButton.Yes):
            p.exit.click()
        self.assertIs(w.pages.currentWidget(), w.home)
        self.stop(w)
        with closing(sqlite3.connect(w.database.game_path)) as db:
            self.assertEqual(dict(db.execute("SELECT id,status FROM sessions")),
                             {previous: "completed", p.game.id: "abandoned"})
            self.assertEqual(db.execute("SELECT count(*) FROM throws").fetchone()[0], 4)
            self.assertEqual(db.execute("SELECT count(*) FROM official_count_up").fetchone()[0], 0)

    def test_ble_disconnect_and_separate_results_after_restart(self):
        w = self.window
        w.home.diagnostics.emit()
        w._on_status("connected", "test")
        w._on_event(decode_notification(bytes.fromhex("a20350004b")))
        w.back.click()
        w.home.rounds.setValue(1)
        w.home.play.click()
        p = w.play
        self.assertFalse(p.sim.isVisible())
        for code in (80, 81, 82):
            w._on_event(decode_notification(bytes((0xA2, 3, code, 0, 0))))
        self.assertTrue(p.timer.isActive())
        w._on_status("disconnected", "test")
        self.assertFalse(p.timer.isActive())
        w._on_status("connected", "test")
        w._on_event(decode_notification(bytes.fromhex("a20354004b")))
        self.assertEqual(p.game.status, "in_progress")
        p.pause.click()
        w._on_event(decode_notification(bytes.fromhex("a20354004b")))
        self.assertEqual(p.game.status, "completed")
        self.assertEqual(w.rounds.engine.current.score, 60)
        p.exit.click()
        self.stop(w)
        with closing(sqlite3.connect(w.database.path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM throws").fetchone()[0], 1)
        second = self.launch()
        self.wait(lambda: second.home.results[0][1].text() == "160 点")

    def test_short_auto_game_fullscreen_and_quit_mid_retry(self):
        w = self.window
        w.home.rounds.setValue(1)
        w.home.mode.setCurrentIndex(w.home.mode.findData("auto"))
        w.home.wait.setValue(0.1)
        w.home.play.click()
        w.play.full.click()
        self.wait(w.isFullScreen)
        QTest.keyClick(w, Qt.Key.Key_F11)
        self.wait(lambda: not w.isFullScreen())
        for _ in range(3):
            w.play.miss.click()
        self.wait(lambda: w.play.retry.isVisible())
        w.play.retry.click()
        w.play.miss.click()
        self.stop(w)
        with closing(sqlite3.connect(w.database.game_path)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM sessions WHERE status='abandoned'").fetchone()[0], 1)
