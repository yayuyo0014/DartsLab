"""Optional offscreen Qt smoke test; no dartboard required."""
import os
import tempfile
import unittest

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
try:
    from PySide6.QtCore import QSettings, Qt
    from PySide6.QtTest import QTest
    from PySide6.QtWidgets import QApplication
    from app.ui.main_window import MainWindow
except ImportError:
    QApplication = None


@unittest.skipIf(QApplication is None, "PySide6 is not installed")
class UiSmokeTests(unittest.TestCase):
    def test_simulate_and_close(self):
        app = QApplication.instance() or QApplication([])
        with tempfile.TemporaryDirectory() as folder:
            settings = QSettings(f"{folder}/settings.ini", QSettings.Format.IniFormat)
            window = MainWindow(settings=settings)
            window.show()
            try:
                QTest.qWait(30)
                QTest.mouseClick(window.sim_buttons[0], Qt.MouseButton.LeftButton)
                self.assertEqual(window.hit.text(), "INNER BULL")
                QTest.qWait(30)
                QTest.mouseClick(window.sim_buttons[2], Qt.MouseButton.LeftButton)
                self.assertEqual(window.hit.text(), "T20")
                self.assertEqual(window.count.text(), "2")
                self.assertNotEqual(window.interval.text(), "— 秒")
                window.sim_change.click()
                self.assertEqual(window.hit.text(), "CHANGE")
                self.assertEqual(window.interval.text(), "— 秒")
                window.clear.click()
                self.assertEqual(window.log.rowCount(), 0)
                self.assertEqual(window.count.text(), "0")
            finally:
                window.close()
                for _ in range(150):
                    QTest.qWait(10)
                    if window._stopped:
                        break
                self.assertTrue(window._stopped)
                app.processEvents()


if __name__ == "__main__":
    unittest.main()
