"""Exercise the actual Qt controls without a Bluetooth adapter."""
import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QSettings, QTimer
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication, QComboBox, QDialogButtonBox, QDoubleSpinBox
except ImportError:
    QApplication = None

if QApplication is not None:
    from app.core.events import decode_notification
    from app.core.rounds import ChangeMode
    from app.ui.main_window import MainWindow
    from app.ui.round_panel import RoundEditor


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class RoundUiTests(unittest.TestCase):
    def setUp(self):
        self.app = QApplication.instance() or QApplication([])
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.settings = QSettings(f"{folder.name}/settings.ini", QSettings.Format.IniFormat)
        self.window = MainWindow(settings=self.settings)
        self.addCleanup(self.close_window)
        self.panel = self.window.rounds
        self.engine = self.panel.engine
        self.window.show()
        QTest.qWait(20)

    def close_window(self):
        self.window.close()
        for _ in range(150):
            QTest.qWait(10)
            if self.window._stopped:
                break
        self.assertTrue(self.window._stopped)
        self.app.processEvents()

    def test_lock_manual_change_log_and_undo(self):
        w, p = self.window, self.panel
        w.sim_buttons[2].click()
        p.miss.click()
        w.sim_buttons[0].click()
        self.assertIn("110 点", p.title.text())
        self.assertIn("MISS", p.positions[1].text())
        self.assertIn("待機", p.status.text())
        self.assertFalse(p.miss.isEnabled())
        w.sim_buttons[3].click()
        self.assertIn("入力ロック", w.log.item(3, 2).text())
        self.assertEqual(self.engine.current.score, 110)
        p.change.click()
        self.assertFalse(p.timer.isActive())
        self.assertIn("ラウンド 2", p.title.text())
        w.clear.click()
        self.assertEqual(len(self.engine.inputs), 5)
        p.undo.click()
        self.assertEqual(self.engine.current.score, 60)
        self.assertIn("ラウンド 1", p.title.text())

    def test_auto_timer_and_config_dialog(self):
        def set_options():
            dialog = self.app.activeModalWidget()
            dialog.findChild(QComboBox).setCurrentIndex(1)
            wait, threshold = dialog.findChildren(QDoubleSpinBox)
            wait.setValue(0.2)
            threshold.setValue(5.5)
            dialog.accept()

        QTimer.singleShot(0, set_options)
        self.panel.options.click()
        self.assertEqual(self.engine.mode, ChangeMode.AUTO)
        self.assertEqual(self.settings.value("round/threshold", type=float), 5.5)
        for _ in range(3):
            self.window.sim_hit.click()
        self.assertFalse(self.panel.change.isEnabled())
        for _ in range(100):
            QTest.qWait(10)
            if self.engine.number == 2:
                break
        self.assertEqual(self.engine.number, 2)
        self.assertIn("前回 150 点", self.panel.detail.text())
        self.assertFalse(self.panel.timer.isActive())

    def test_disconnect_reconnect_explicit_resume(self):
        w, p = self.window, self.panel
        w._on_status("connecting", "test")
        w._on_event(decode_notification(bytes.fromhex("a20350004b")))
        self.assertEqual(self.engine.current.score, 0)
        self.assertIn("入力元未接続", w.log.item(0, 2).text())
        w._on_status("connected", "test")
        for _ in range(3):
            w._on_event(decode_notification(bytes.fromhex("a20350004b")))
        self.assertTrue(p.timer.isActive())
        w._on_status("disconnected", "test")
        self.assertFalse(p.timer.isActive())
        self.assertFalse(p.pause.isEnabled())
        w._on_status("connected", "test")
        w._on_event(decode_notification(bytes.fromhex("a20354004b")))
        self.assertEqual(self.engine.number, 1)
        self.assertFalse(p.timer.isActive())
        self.assertEqual(p.pause.text(), "再開")
        p.pause.click()
        self.assertTrue(p.timer.isActive())
        w._on_event(decode_notification(bytes.fromhex("a20354004b")))
        self.assertEqual(self.engine.number, 2)

    def test_editor_selects_history_preserves_sources_and_requires_resume(self):
        w, p = self.window, self.panel
        w.sim_buttons[2].click()
        w.sim_buttons[0].click()
        p.change.click()
        self.assertIn("順序不明", p.detail.text())
        w.sim_buttons[3].click()

        def correct():
            dialog = self.app.activeModalWidget()
            if not isinstance(dialog, RoundEditor):
                dialog.reject()
                return
            dialog.number.setCurrentIndex(1)
            dialog.grid.itemAtPosition(2, 2).widget().click()
            choice = dialog.rows[0][1]
            choice.setCurrentIndex(choice.findData(60))
            dialog.known.click()
            dialog.findChild(QDialogButtonBox).button(QDialogButtonBox.StandardButton.Save).click()

        QTimer.singleShot(0, correct)
        p.edit.click()
        turn = self.engine.completed[0]
        self.assertEqual([d.name for d in turn.throws], ["D20", "MISS", "INNER BULL"])
        self.assertEqual(turn.throws[0].event.segment.name, "T20")
        self.assertTrue(turn.order_known)
        self.assertEqual(turn.score, 90)
        self.assertTrue(self.engine.paused)
        w.sim_hit.click()
        self.assertEqual(self.engine.current.score, 20)
        p.pause.click()
        w.sim_hit.click()
        self.assertEqual(self.engine.current.score, 70)
        self.assertIn("一時停止", p.detail.text())
