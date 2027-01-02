"""DartsLab's independent live-analysis desktop window (not a game client)."""
from __future__ import annotations

import queue
import sys
import time
from pathlib import Path

from PySide6.QtCore import QSettings, QTimer, QUrl, Qt
from PySide6.QtGui import QDesktopServices
from PySide6.QtWidgets import (
    QApplication, QCheckBox, QDialog, QDialogButtonBox, QFileDialog, QFrame, QGridLayout, QHeaderView, QHBoxLayout,
    QLabel, QLineEdit, QMainWindow, QMessageBox, QPushButton, QTableWidget, QTableWidgetItem,
    QVBoxLayout, QWidget,
)

from app.core.events import EventKind
from experiments.companion.analysis_runtime import AnalysisRuntime, Metrics
from experiments.companion.header_display import HeaderDisplay
from experiments.companion.header_frames import locate_tesseract
from experiments.companion.play_launcher import DEFAULT_OPTIONS, PlayLauncher, find_scrcpy, parse_options

STYLE = """
QMainWindow, QWidget { background: #101820; color: #e4edf5; font-size: 13px; }
QLabel#title { font-size: 27px; font-weight: 700; color: #f5f7fa; }
QLabel#caption { color: #a7b7c8; }
QLabel#metricValue { font-size: 29px; font-weight: 700; color: #83e0cc; }
QFrame#panel { background: #182632; border: 1px solid #2a3c4a; border-radius: 9px; }
QFrame#panel QLabel { background: transparent; }
QPushButton { background: #243744; color: #ecf3fa; border: 1px solid #405a6b; padding: 9px 13px; border-radius: 6px; }
QPushButton:hover { background: #304956; }
QPushButton:disabled { color: #738594; border-color: #293842; background: #16232c; }
QPushButton#primary { background: #176957; border-color: #279881; font-weight: 700; }
QTableWidget { background: #15222c; alternate-background-color: #192b37; border: 1px solid #304452; gridline-color: #263946; }
QHeaderView::section { background: #253b49; color: #d4e3ed; padding: 7px; border: 0; }
"""


def caption(text):
    label = QLabel(text)
    label.setObjectName("caption")
    label.setWordWrap(True)
    return label


class AnalysisWindow(QMainWindow):
    def __init__(self):
        super().__init__()
        self.setWindowTitle("DartsLab — ライブ解析")
        self.resize(1060, 720)
        self.settings = QSettings("DartsLab", "Analysis")
        self.engine_path = self.settings.value("tesseract", "", type=str) or None
        self.metrics = Metrics()
        self.header_display = HeaderDisplay(self.settings.value("solo_change_preview", True, type=bool))
        self.runtime = None
        self.launcher = None
        self.launch_messages = queue.SimpleQueue()
        self.messages = queue.SimpleQueue()
        self.run_id = 0
        self.closing = False
        self.values = {}

        root = QWidget()
        self.setCentralWidget(root)
        layout = QVBoxLayout(root)
        layout.setContentsMargins(24, 20, 24, 20)
        layout.setSpacing(12)
        title = QLabel("DartsLab  /  ライブ解析")
        title.setObjectName("title")
        layout.addWidget(title)

        controls = QHBoxLayout()
        self.play_btn = QPushButton("▶ プレイ開始")
        self.play_btn.setObjectName("primary")
        self.play_btn.clicked.connect(self.play)
        self.receive_btn = QPushButton("投球通知を受信開始")
        self.receive_btn.setEnabled(False)
        self.receive_btn.setToolTip("公式DARTSLIVE HOMEでボードへの接続を確認してから押す")
        self.receive_btn.clicked.connect(self.request_receive)
        self.start_btn = QPushButton("USB受信のみ")
        self.start_btn.clicked.connect(lambda: self.start())
        self.launch_settings_btn = QPushButton("起動設定")
        self.launch_settings_btn.clicked.connect(self.launch_settings)
        self.stop_btn = QPushButton("終了・停止")
        self.stop_btn.clicked.connect(self.stop)
        self.stop_btn.setEnabled(False)
        self.engine_btn = QPushButton("OCRエンジンを選択")
        self.engine_btn.clicked.connect(self.select_engine)
        install_btn = QPushButton("Tesseractの導入")
        install_btn.clicked.connect(lambda: QDesktopServices.openUrl(
            QUrl("https://tesseract-ocr.github.io/tessdoc/Installation.html")))
        for button in (self.play_btn, self.receive_btn, self.stop_btn, self.launch_settings_btn, self.start_btn, self.engine_btn, install_btn):
            controls.addWidget(button)
        controls.addStretch()
        layout.addLayout(controls)
        self.solo_preview = QCheckBox("ソロ：CHANGEで次ラウンドを仮表示")
        self.solo_preview.setChecked(self.header_display.solo_prediction)
        self.solo_preview.setToolTip("対戦ではOFF。左上のラウンドが読めたら照合します。")
        self.solo_preview.toggled.connect(self.set_solo_preview)
        layout.addWidget(self.solo_preview)

        self.launch_status = caption("一括起動: 停止中")
        layout.addWidget(self.launch_status)
        self.ble_status = caption("投球通知: 停止中")
        self.image_status = caption("画像転送: 停止中")
        self.engine_status = caption("")
        layout.addWidget(self.ble_status)
        layout.addWidget(self.image_status)
        layout.addWidget(self.engine_status)
        self.refresh_engine()

        grid = QGridLayout()
        grid.setSpacing(10)
        for i, (key, label, value) in enumerate((
            ("mode", "ゲーム名候補", "—"),
            ("round", "ラウンド", "—"),
            ("last", "最後の命中", "—"),
            ("hits", "受信命中数", "0"),
            ("bull", "ブル割合（受信命中中）", "—"),
            ("interval", "平均通知間隔（10秒未満）", "—"),
        )):
            panel = QFrame()
            panel.setObjectName("panel")
            p = QVBoxLayout(panel)
            p.setContentsMargins(14, 12, 14, 12)
            p.addWidget(caption(label))
            v = QLabel(value)
            v.setObjectName("metricValue")
            v.setWordWrap(True)
            p.addWidget(v)
            self.values[key] = v
            grid.addWidget(panel, i // 3, i % 3)
        layout.addLayout(grid)
        self.header_status = caption("OCR未確認")
        layout.addWidget(self.header_status)
        self.game_status = caption("試合記録: 停止中")
        layout.addWidget(self.game_status)

        layout.addWidget(QLabel("ライブ通知履歴"))
        self.table = QTableWidget(0, 6)
        self.table.setHorizontalHeaderLabels(["受信時刻", "通知", "参考得点", "間隔", "連番", "備考"])
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.Stretch)
        self.table.setEditTriggers(QTableWidget.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QTableWidget.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        layout.addWidget(self.table, 1)

        footer = QHBoxLayout()
        self.save_status = caption("保存: USB受信開始後にローカルCSVを作成（画像は保存しない）")
        footer.addWidget(self.save_status, 1)
        open_folder = QPushButton("保存先を開く")
        open_folder.clicked.connect(self.open_folder)
        footer.addWidget(open_folder)
        layout.addLayout(footer)
        self.timer = QTimer(self)
        self.timer.timeout.connect(self.drain)
        self.timer.start(100)

    def set_solo_preview(self, enabled: bool):
        self.header_display.set_solo_prediction(enabled)
        self.settings.setValue("solo_change_preview", enabled)

    def refresh_engine(self):
        try:
            self.engine_path = locate_tesseract(self.engine_path)
            self.engine_status.setText("OCRエンジン: Tesseract 準備済み")
        except RuntimeError:
            self.engine_status.setText("OCRエンジン未設定。Tesseractを導入または選択（投球受信のみ利用可）")

    def select_engine(self):
        name, _ = QFileDialog.getOpenFileName(self, "Tesseractの実行ファイルを選択",
                                             self.engine_path or "", "実行ファイル (*.exe);;すべて (*)")
        if name:
            self.engine_path = name
            self.settings.setValue("tesseract", name)
            self.refresh_engine()

    def open_folder(self):
        path = Path("data/companion-probe").resolve()
        path.mkdir(parents=True, exist_ok=True)
        QDesktopServices.openUrl(QUrl.fromLocalFile(str(path)))

    def launch_settings(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("プレイ開始の設定")
        dialog.resize(630, 250)
        layout = QVBoxLayout(dialog)
        layout.addWidget(QLabel("scrcpyの実行ファイル"))
        row = QHBoxLayout()
        exe = QLineEdit(self.settings.value("scrcpy_path", "", type=str)
                        or find_scrcpy() or "")
        row.addWidget(exe, 1)
        browse = QPushButton("選択")
        def select():
            path, _ = QFileDialog.getOpenFileName(dialog, "scrcpy.exeを選択", exe.text(),
                                                 "実行ファイル (*.exe);;すべて (*)")
            if path:
                exe.setText(path)
        browse.clicked.connect(select)
        row.addWidget(browse)
        layout.addLayout(row)
        layout.addWidget(QLabel("scrcpyオプション（接続先と公式アプリは自動指定）"))
        options = QLineEdit(self.settings.value("scrcpy_options", DEFAULT_OPTIONS, type=str))
        layout.addWidget(options)
        reset = QPushButton("既定に戻す")
        reset.clicked.connect(lambda: options.setText(DEFAULT_OPTIONS))
        layout.addWidget(reset)
        restart = QCheckBox("開始前に公式アプリを再起動する（プレイ中の試合は中断されます）")
        restart.setChecked(self.settings.value("restart_official", False, type=bool))
        layout.addWidget(restart)
        layout.addWidget(caption("初回はPixel側のProbeで自分のボードを登録し、PC一括起動を許可してください。"))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        def save():
            try:
                parse_options(options.text())
                path = find_scrcpy(exe.text().strip())
                if path is None:
                    raise ValueError("scrcpy.exeを選択してください")
            except ValueError as exc:
                QMessageBox.warning(dialog, "起動設定", str(exc))
                return
            self.settings.setValue("scrcpy_path", path)
            self.settings.setValue("scrcpy_options", options.text())
            self.settings.setValue("restart_official", restart.isChecked())
            dialog.accept()
        buttons.accepted.connect(save)
        buttons.rejected.connect(dialog.reject)
        layout.addWidget(buttons)
        return dialog.exec() == QDialog.DialogCode.Accepted

    def play(self):
        if self.runtime is not None or self.launcher is not None:
            return
        exe = find_scrcpy(self.settings.value("scrcpy_path", "", type=str) or None)
        if exe is None:
            if not self.launch_settings():
                return
            exe = find_scrcpy(self.settings.value("scrcpy_path", "", type=str) or None)
            if exe is None:
                return
        self.settings.setValue("scrcpy_path", exe)
        options = self.settings.value("scrcpy_options", DEFAULT_OPTIONS, type=str)
        try:
            parse_options(options)
        except ValueError as exc:
            QMessageBox.warning(self, "起動設定", str(exc))
            return
        self.launcher = PlayLauncher(exe, options, lambda kind, value: self.launch_messages.put((kind, value)),
                                     restart_official=self.settings.value("restart_official", False, type=bool))
        self.launch_status.setText("一括起動: 準備中")
        self._controls()
        self.launcher.start()

    def request_receive(self):
        if self.launcher and self.launcher.request_receive():
            self.launch_status.setText("投球通知の受信開始を要求中…")
            self._controls()

    def _controls(self):
        busy = self.runtime is not None or self.launcher is not None
        available = not busy and not self.closing
        self.play_btn.setEnabled(available)
        self.start_btn.setEnabled(available)
        self.engine_btn.setEnabled(available)
        self.launch_settings_btn.setEnabled(available)
        stopping = ((self.runtime is not None and self.runtime.stop_event.is_set())
                    or (self.launcher is not None and self.launcher.stop_event.is_set()))
        self.stop_btn.setEnabled(busy and not stopping and not self.closing)
        self.receive_btn.setEnabled(self.launcher is not None and self.launcher.receive_ready.is_set()
                                    and not stopping and not self.closing)

    def start(self, *, adb=None, serial=None):
        if self.runtime is not None:
            return False
        self.run_id += 1
        token = self.run_id
        self.metrics = Metrics()
        self.header_display.reset()
        self.table.setRowCount(0)
        for key in self.values:
            self.values[key].setText("0" if key == "hits" else "—")
        self.header_status.setText("ゲーム名・ラウンドの候補を待っています")
        self.game_status.setText("試合記録: 画面認識待ち")
        self.ble_status.setText("投球通知の受信待ち")
        self.image_status.setText("PC画像転送待ち")
        self.runtime = AnalysisRuntime(lambda kind, value: self.messages.put((token, kind, value)),
                                       engine=self.engine_path, adb=adb, serial=serial)
        try:
            self.runtime.start()
        except (OSError, RuntimeError, ValueError) as exc:
            QMessageBox.warning(self, "受信開始失敗", str(exc))
            self.runtime = None
            self.ble_status.setText("停止中")
            self.image_status.setText("停止中")
            self._controls()
            return False
        self.save_status.setText(f"保存先: {self.runtime.paths['throws'].parent.resolve()}（投球・OCR・試合境界のCSV）")
        self._controls()
        return True

    def stop(self):
        if self.launcher:
            self.launcher.stop()
        if self.runtime:
            self.runtime.stop()
            self.header_display.reset()
            self.values["mode"].setText("—")
            self.values["round"].setText("—")
            self.header_status.setText("停止中")
            self.game_status.setText("試合記録: 停止中")
            self.ble_status.setText("投球通知: 停止処理中")
            self.image_status.setText("画像転送: 停止処理中")
        self._controls()

    def drain(self):
        for _ in range(30):
            try:
                kind, value = self.launch_messages.get_nowait()
            except queue.Empty:
                break
            if kind == "status":
                self.launch_status.setText(value)
            elif kind == "ready":
                if self.launcher and not self.launcher.stop_event.is_set() and not self.closing:
                    if not self.start(adb=value[0], serial=value[1]):
                        self.launcher.stop()
            elif kind == "receive_available":
                self._controls()
            elif kind == "done":
                if self.runtime and not self.runtime.stop_event.is_set():
                    self.stop()
        if self.launcher is not None and not self.launcher.alive:
            # The worker enqueues done before exiting. Runtime cleanup also
            # waits for the existing worker threads below.
            self.launcher = None
            self._controls()
        for _ in range(250):
            try:
                token, kind, value = self.messages.get_nowait()
            except queue.Empty:
                break
            if token != self.run_id or (self.runtime and self.runtime.stop_event.is_set()):
                continue
            if kind == "throw":
                self.add_throw(value)
            elif kind == "header":
                reading, confirmed, elapsed = value
                self.header_display.observe(reading, confirmed, elapsed, time.monotonic())
            elif kind == "banner":
                event, elapsed = value
                self.header_display.observe_banner(event, elapsed, time.monotonic())
            elif kind == "header_clear":
                self.header_display.interrupted()
            elif kind == "game_status":
                self.game_status.setText(value)
            elif kind == "ble":
                self.ble_status.setText(value)
            elif kind == "image":
                self.image_status.setText(value)
            elif kind in ("ocr", "engine"):
                self.engine_status.setText(value)
        if self.runtime and not self.runtime.stop_event.is_set():
            view = self.header_display.view(time.monotonic())
            header = view.header
            mode = header.mode if header and header.mode is not None else "—"
            round_text = (f"{header.round}/{header.max_round}"
                          if header and header.round is not None else "—")
            for key, value in (("mode", mode), ("round", round_text)):
                if self.values[key].text() != value:
                    self.values[key].setText(value)
            status = view.status
            if self.header_status.text() != status:
                self.header_status.setText(status)
        if self.runtime and not any(t.is_alive() for t in self.runtime.threads):
            self.ble_status.setText("投球通知: 停止中")
            self.image_status.setText("画像転送: 停止中")
            self.runtime = None
            self.header_display.reset()
            self.values["mode"].setText("—")
            self.values["round"].setText("—")
            self.header_status.setText("停止中")
            self.game_status.setText("試合記録: 停止中")
            self._controls()
        if self.closing and self.runtime is None and self.launcher is None:
            self.close()

    def add_throw(self, reading):
        event = reading.event
        self.metrics.accept(reading)
        if event.kind == EventKind.CHANGE:
            self.header_display.board_change(time.monotonic())
        interval = "—" if reading.interval is None else f"{reading.interval:.3f}秒"
        if reading.interval is not None and reading.interval >= 10:
            interval += "（除外）"
        label = event.segment.name if event.segment else event.kind.value.upper()
        if event.segment:
            self.values["last"].setText(label)
        self.values["hits"].setText(str(self.metrics.hits))
        ratio = self.metrics.bull_ratio
        avg = self.metrics.average_interval
        self.values["bull"].setText("—" if ratio is None else f"{ratio:.1%}")
        self.values["interval"].setText("—" if avg is None else f"{avg:.3f}秒")
        self.table.insertRow(0)
        values = (event.received_at.astimezone().strftime("%H:%M:%S.%f")[:-3], label,
                  str(event.segment.score) if event.segment else "—", interval,
                  str(reading.sequence), f"欠落 {reading.missing}" if reading.missing else "")
        for i, value in enumerate(values):
            item = QTableWidgetItem(value)
            item.setTextAlignment(Qt.AlignmentFlag.AlignVCenter)
            self.table.setItem(0, i, item)
        if self.table.rowCount() > 150:
            self.table.removeRow(self.table.rowCount() - 1)

    def closeEvent(self, event):
        if self.runtime is not None or self.launcher is not None:
            self.closing = True
            self.stop()
            event.ignore()
        else:
            event.accept()


def main():
    app = QApplication(sys.argv)
    app.setStyleSheet(STYLE)
    window = AnalysisWindow()
    window.show()
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
