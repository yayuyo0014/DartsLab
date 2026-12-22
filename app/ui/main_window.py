"""Minimal, native desktop diagnostic UI for the foundation milestone."""
from pathlib import Path

from PySide6.QtCore import QSettings, QStandardPaths, Qt, Slot
from PySide6.QtWidgets import (
    QAbstractItemView,
    QComboBox,
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QHeaderView,
    QLabel,
    QMainWindow,
    QLayout,
    QPushButton,
    QScrollArea,
    QSizePolicy,
    QTableWidget,
    QTableWidgetItem,
    QVBoxLayout,
    QWidget,
)

from app.bluetooth.controller import BluetoothController
from app.core.diagnostics import DiagnosticTracker
from app.core.events import CHANGE_CODE, EventKind, InputEvent, SEGMENTS, simulate
from app.database.worker import DatabaseWorker
from .history import SavedHistory
from .round_panel import RoundPanel


STYLESHEET = """
QMainWindow, QDialog, QWidget#root { background: #10171d; color: #e7eef2; }
QWidget { font-family: "Segoe UI", "Yu Gothic UI", sans-serif; font-size: 14px; }
QLabel, QCheckBox { color: #e7eef2; }
QLabel[muted="true"] { color: #a8b8c4; }
QFrame#panel { background: #19232b; border: 1px solid #2b3c47; border-radius: 12px; }
QLabel#brand { color: #eff9f8; font-size: 29px; font-weight: 700; }
QLabel#dart { color: #9af3d9; background: #20363a; border-radius: 6px; padding: 8px 2px; font-size: 17px; font-weight: 650; }
QLabel#hit { color: #76e0cb; font-size: 36px; font-weight: 700; }
QLabel#points { color: #eff9f8; font-size: 25px; font-weight: 650; }
QLabel#sectionTitle { color: #eff9f8; font-size: 17px; font-weight: 650; }
QLabel#status { background: #273843; color: #e7eef2; padding: 8px 13px; border-radius: 7px; }
QLabel#status[connected="true"] { background: #20423c; color: #9af3d9; }
QLabel#error { color: #ffb7a1; }
QPushButton, QComboBox, QDoubleSpinBox {
    background: #263743; border: 1px solid #415661; border-radius: 7px;
    padding: 6px 11px; color: #edf5f5;
}
QPushButton:hover, QComboBox:hover { background: #344957; border-color: #7995a3; }
QPushButton:focus, QComboBox:focus { border: 2px solid #76e0cb; }
QPushButton:disabled, QComboBox:disabled { background: #26323a; color: #84939d; border-color: #32414a; }
QPushButton#primary { background: #16766c; color: white; border-color: #25968c; font-weight: 650; }
QPushButton#primary:hover { background: #1c8a7f; }
QPushButton#primary:disabled { background: #26323a; color: #84939d; border-color: #32414a; }
QComboBox QAbstractItemView { background: #24343e; color: #edf5f5; selection-background-color: #286a64; }
QTableWidget { background: #141e25; alternate-background-color: #1c2a33;
    color: #e5edf0; border: 1px solid #30434f; gridline-color: #30434f; border-radius: 6px; }
QHeaderView::section { background: #263943; color: #c7d6df; padding: 7px; border: none; }
QTableWidget::item:selected { background: #286a64; color: white; }
QScrollArea, QWidget#sideContent { background: transparent; border: 0; }
QScrollBar:vertical { background: #19232b; width: 12px; }
QScrollBar::handle:vertical { background: #50636e; min-height: 25px; border-radius: 5px; }
"""


def label(text: str, *, muted: bool = False, object_name: str | None = None) -> QLabel:
    widget = QLabel(text)
    if muted:
        widget.setProperty("muted", True)
    if object_name:
        widget.setObjectName(object_name)
    return widget


def panel() -> QFrame:
    widget = QFrame()
    widget.setObjectName("panel")
    return widget


def button(text: str, *, primary: bool = False) -> QPushButton:
    widget = QPushButton(text)
    widget.setMinimumHeight(35)
    if primary:
        widget.setObjectName("primary")
    return widget


class MainWindow(QMainWindow):
    def __init__(self, controller=None, settings=None, *, database_path=None):
        super().__init__()
        self.setWindowTitle("DartsLab — 接続と命中テスト")
        self.resize(1120, 760)
        self.setMinimumSize(860, 660)
        self._controller = controller or BluetoothController(self)
        self._settings = settings if settings is not None else QSettings("DartsLab", "DartsLab")
        if database_path is None:
            if settings is not None and settings.format() == QSettings.Format.IniFormat:
                directory = Path(settings.fileName()).parent
            else:
                directory = Path(QStandardPaths.writableLocation(QStandardPaths.StandardLocation.AppLocalDataLocation))
            database_path = directory / "diagnostics.sqlite3"
        self.database = DatabaseWorker(Path(database_path), self)
        self.history = None
        self._ble_stopped = False
        self._save_failed = False
        self._tracker = DiagnosticTracker()
        self._state = "disconnected"
        self._busy = False
        self._closing = False
        self._stopped = False
        self._build()
        self._bind()
        self._refresh_controls()
        self.database.start()

    def _build(self):
        root = QWidget()
        root.setObjectName("root")
        self.setCentralWidget(root)
        self.setStyleSheet(STYLESHEET)
        outer = QVBoxLayout(root)
        outer.setContentsMargins(24, 20, 24, 16)
        outer.setSpacing(14)

        header = QHBoxLayout()
        title = QVBoxLayout()
        title.setSpacing(1)
        title.addWidget(label("DartsLab", object_name="brand"))
        title.addWidget(label("接続と命中テスト", muted=True))
        header.addLayout(title)
        header.addStretch()
        self.saved = button("保存済み履歴")
        self.saved.setEnabled(False)
        header.addWidget(self.saved)
        self.status = label("未接続", object_name="status")
        header.addWidget(self.status)
        outer.addLayout(header)

        content = QHBoxLayout()
        content.setSpacing(14)
        outer.addLayout(content, 1)

        sidebar = QScrollArea()
        sidebar.setFixedWidth(310)
        sidebar.setWidgetResizable(True)
        sidebar.setHorizontalScrollBarPolicy(Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        side_content = QWidget()
        side_content.setObjectName("sideContent")
        sidebar.setWidget(side_content)
        side = QVBoxLayout(side_content)
        side.setContentsMargins(0, 0, 0, 0)
        side.setSizeConstraint(QLayout.SizeConstraint.SetMinimumSize)
        side.setSpacing(10)
        content.addWidget(sidebar, 0)

        connection = panel()
        connection_layout = QVBoxLayout(connection)
        connection_layout.setContentsMargins(14, 13, 14, 13)
        connection_layout.setSpacing(8)
        connection_layout.addWidget(label("Bluetooth", object_name="sectionTitle"))
        hint = label("ボードの電源を入れ、公式アプリとの接続を解除してから検索。", muted=True)
        hint.setWordWrap(True)
        connection_layout.addWidget(hint)
        self.scan = button("機器を検索")
        connection_layout.addWidget(self.scan)
        self.devices = QComboBox()
        self.devices.setMinimumHeight(35)
        self.devices.setMinimumContentsLength(12)
        self.devices.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.devices.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Fixed)
        connection_layout.addWidget(self.devices)
        conn_row = QHBoxLayout()
        self.connect_button = button("接続", primary=True)
        self.disconnect_button = button("切断")
        conn_row.addWidget(self.connect_button)
        conn_row.addWidget(self.disconnect_button)
        connection_layout.addLayout(conn_row)
        self.connection_note = label("周辺の機器を検索してください", muted=True)
        self.connection_note.setWordWrap(True)
        connection_layout.addWidget(self.connection_note)
        side.addWidget(connection)

        sim = panel()
        sim_layout = QVBoxLayout(sim)
        sim_layout.setContentsMargins(14, 13, 14, 13)
        sim_layout.setSpacing(8)
        sim_layout.addWidget(label("テスト入力", object_name="sectionTitle"))
        sim_hint = label("ボード未接続時に命中通知を模擬します。実際の投球ではありません。", muted=True)
        sim_hint.setWordWrap(True)
        sim_layout.addWidget(sim_hint)
        self.segment_choice = QComboBox()
        self.segment_choice.setMinimumHeight(35)
        for code in [0x52, 0x51] + list(range(1, 81)):
            self.segment_choice.addItem(SEGMENTS[code].name, code)
        sim_layout.addWidget(self.segment_choice)
        self.sim_hit = button("選択したエリアに命中", primary=True)
        sim_layout.addWidget(self.sim_hit)
        self.sim_buttons = []
        quick = QGridLayout()
        for index, (name, code) in enumerate((("IN BULL", 0x52), ("OUT BULL", 0x51), ("T20", 0x50), ("S20", 0x14))):
            control = button(name)
            control.clicked.connect(lambda _checked=False, c=code: self._simulate(c))
            self.sim_buttons.append(control)
            quick.addWidget(control, index // 2, index % 2)
        sim_layout.addLayout(quick)
        self.sim_change = button("チェンジ通知を模擬")
        sim_layout.addWidget(self.sim_change)
        side.addWidget(sim)

        self.error_label = label("", object_name="error")
        self.error_label.setWordWrap(True)
        self.error_label.setMaximumWidth(294)
        side.addWidget(self.error_label)
        side.addStretch(1)

        main = QVBoxLayout()
        main.setSpacing(12)
        content.addLayout(main, 1)

        self.rounds = RoundPanel(self._settings, on_update=self.database.save)
        main.addWidget(self.rounds)
        live = panel()
        live_layout = QVBoxLayout(live)
        live_layout.setContentsMargins(16, 10, 16, 10)
        live_top = QHBoxLayout()
        live_top.addWidget(label("直近の受信（ロック中も表示）", object_name="sectionTitle"))
        live_top.addStretch()
        self.source = label("—", muted=True)
        live_top.addWidget(self.source)
        live_layout.addLayout(live_top)
        received = QHBoxLayout()
        self.hit = label("—", object_name="hit")
        self.points = label("— 点", object_name="points")
        received.addWidget(self.hit)
        received.addStretch()
        received.addWidget(self.points)
        live_layout.addLayout(received)
        metrics = QHBoxLayout()
        self.count = label("0")
        self.interval = label("— 秒")
        metrics.addWidget(label("命中通知数", muted=True))
        metrics.addWidget(self.count)
        metrics.addStretch()
        metrics.addWidget(label("直前の命中通知から", muted=True))
        metrics.addWidget(self.interval)
        live_layout.addLayout(metrics)
        main.addWidget(live)

        history = panel()
        history_layout = QVBoxLayout(history)
        history_layout.setContentsMargins(16, 12, 16, 12)
        history_top = QHBoxLayout()
        history_top.addWidget(label("受信ログ", object_name="sectionTitle"))
        history_top.addStretch()
        self.clear = button("ログをクリア")
        history_top.addWidget(self.clear)
        history_layout.addLayout(history_top)
        self.log = QTableWidget(0, 4)
        self.log.setHorizontalHeaderLabels(["受信時刻", "入力", "内容", "通知データ"])
        self.log.verticalHeader().setVisible(False)
        self.log.setAlternatingRowColors(True)
        self.log.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.log.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.log.setWordWrap(False)
        h = self.log.horizontalHeader()
        h.setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        h.setSectionResizeMode(2, QHeaderView.ResizeMode.Stretch)
        history_layout.addWidget(self.log, 1)
        main.addWidget(history, 1)
        self.db_status = label("診断DBを準備中…")
        self.db_status.setTextFormat(Qt.TextFormat.PlainText)
        self.db_status.setWordWrap(True)
        self.db_status.setToolTip(str(self.database.path))
        outer.addWidget(self.db_status)

    def _bind(self):
        c = self._controller
        self.saved.clicked.connect(self._show_history)
        self.database.ready.connect(self._database_ready)
        self.database.failed.connect(self._database_error)
        self.database.finished.connect(self._database_finished)
        self.scan.clicked.connect(self._scan)
        self.connect_button.clicked.connect(self._connect_selected)
        self.disconnect_button.clicked.connect(self._disconnect)
        self.rounds.manual_input.connect(self._on_event)
        self.rounds.timing_reset.connect(self._reset_interval)
        self.devices.currentIndexChanged.connect(self._refresh_controls)
        self.sim_hit.clicked.connect(lambda: self._simulate(self.segment_choice.currentData()))
        self.sim_change.clicked.connect(lambda: self._simulate(CHANGE_CODE))
        self.clear.clicked.connect(self._clear)
        c.devices_found.connect(self._on_devices)
        c.status_changed.connect(self._on_status)
        c.input_received.connect(self._on_event)
        c.error.connect(self._on_error)
        c.busy_changed.connect(self._on_busy)
        c.stopped.connect(self._on_stopped)

    @Slot()
    def _scan(self):
        self.error_label.clear()
        self.connection_note.setText("検索中…約8秒お待ちください")
        self.devices.clear()
        self._controller.scan()

    @Slot()
    def _connect_selected(self):
        address = self.devices.currentData()
        if address:
            self.error_label.clear()
            self._controller.connect(address)

    @Slot(object)
    def _on_devices(self, devices):
        self.devices.clear()
        address = self._settings.value("last_ble_address", "", type=str)
        remembered = -1
        for index, dev in enumerate(devices):
            self.devices.addItem(f"{dev.name} · {dev.address}", dev.address)
            if dev.address == address:
                remembered = index
        if remembered != -1:
            self.devices.setCurrentIndex(remembered)
        self.connection_note.setText(f"{len(devices)}台の機器を検出しました" if devices else "機器が見つかりません。Bluetoothとボードの電源を確認してください。")
        self._refresh_controls()

    def _reset_interval(self):
        self._tracker.reset_timing()
        self.interval.setText("— 秒")

    def _disconnect(self):
        # Freeze the countdown immediately, including while Bleak is closing.
        self.rounds.engine.disconnect()
        self.rounds.refresh()
        self._controller.disconnect()

    @Slot(str, str)
    def _on_status(self, state, detail):
        if state == "disconnected" and self._state == "connected":
            self.rounds.engine.disconnect()
        elif state == "connected":
            self.rounds.engine.reconnect()
        self.rounds.refresh()
        self._state = state
        self._reset_interval()
        self.status.setText({"connected": "接続済み", "connecting": "接続中", "disconnected": "未接続"}.get(state, state))
        self.status.setProperty("connected", state == "connected")
        self.status.style().unpolish(self.status)
        self.status.style().polish(self.status)
        self.connection_note.setText(detail)
        if state == "connected":
            address = self.devices.currentData()
            if address:
                self._settings.setValue("last_ble_address", address)
        self._refresh_controls()

    @Slot(bool)
    def _on_busy(self, busy):
        self._busy = busy
        self._refresh_controls()

    @Slot(str)
    def _on_error(self, error):
        if self._state == "connected" and self.rounds.engine.disconnected:
            # Disconnect failed and the provider still reports an active link.
            self.rounds.engine.reconnect()
            self.rounds.refresh()
        self.error_label.setText(error)
        self.connection_note.setText("操作に失敗しました。再試行できます。")

    def _refresh_controls(self, *_args):
        free = not self._busy and not self._closing
        offline = self._state == "disconnected"
        self.scan.setEnabled(free and offline)
        self.devices.setEnabled(free and offline)
        self.connect_button.setEnabled(free and offline and self.devices.currentData() is not None)
        self.disconnect_button.setEnabled(free and self._state == "connected")
        for control in [self.segment_choice, self.sim_hit, self.sim_change, *self.sim_buttons]:
            control.setEnabled(free and offline)

    def _simulate(self, code):
        if not self._busy and not self._closing and self._state == "disconnected" and code is not None:
            self._on_event(simulate(int(code)))

    @Slot(object)
    def _on_event(self, event: InputEvent):
        previous_number = self.rounds.engine.number
        source_ready = event.source != "ble" or self._state == "connected"
        outcome = self.rounds.engine.accept(event, source_ready=source_ready)
        self.rounds.refresh()
        if previous_number != self.rounds.engine.number:
            self._reset_interval()
        reading = self._tracker.accept(event)
        source_text = {"ble": "Bluetooth", "manual": "手動"}.get(event.source, "テスト")
        self.source.setText(source_text)
        self.count.setText(str(reading.hits))
        self.interval.setText("— 秒" if reading.interval_seconds is None else f"{reading.interval_seconds:.3f} 秒")
        if event.kind == EventKind.HIT and event.segment is not None:
            content = event.segment.name
            self.hit.setText(content)
            self.points.setText(f"{event.segment.score} 点")
        elif event.kind == EventKind.CHANGE:
            content = "CHANGE"
            self.hit.setText("CHANGE")
            self.points.setText("— 点")
        elif event.kind == EventKind.MISS:
            content = "MISS"
            self.hit.setText(content)
            self.points.setText("0 点")
        else:
            content = event.reason or "未知の通知"
            self.hit.setText("不明")
            self.points.setText("— 点")
        if outcome not in ("記録", "進行"):
            content += f"（{outcome}）"
            self.source.setText(f"{source_text} • {outcome}")
        if self.log.rowCount() >= 150:
            self.log.removeRow(0)
        row = self.log.rowCount()
        self.log.insertRow(row)
        stamp = event.received_at.astimezone().strftime("%H:%M:%S.%f")[:-3]
        for column, value in enumerate((stamp, source_text, content, event.raw.hex(" "))):
            self.log.setItem(row, column, QTableWidgetItem(value))
        self.log.scrollToBottom()

    @Slot()
    def _clear(self):
        self._tracker.clear()
        self.log.setRowCount(0)
        self.hit.setText("—")
        self.points.setText("— 点")
        self.count.setText("0")
        self.interval.setText("— 秒")
        self.source.setText("—")

    @Slot()
    def _show_history(self):
        if self.history is None:
            self.history = SavedHistory(self.database, self.rounds.engine, self)
        self.history.show()
        self.history.raise_()
        self.history.load(0)

    @Slot()
    def _database_ready(self):
        self.db_status.setText("非公式 • 両ブル50点 • 診断専用のローカルDBに自動保存中")
        self.saved.setEnabled(not self._closing)

    @Slot(str)
    def _database_error(self, error):
        self._save_failed = True
        self.saved.setEnabled(False)
        self.db_status.setStyleSheet("color: #ffb7a1; font-weight: bold;")
        self.db_status.setText(f"保存失敗 • 自動保存を停止しました。未保存の記録は終了時に失われます。{error}")

    @Slot()
    def _on_stopped(self):
        # Drain BLE first so its final queued events precede the database stop marker.
        self._ble_stopped = True
        if self.database.isFinished():
            self._database_finished()
        else:
            self.database.shutdown()

    @Slot()
    def _database_finished(self):
        if self._ble_stopped and not self._stopped:
            self._stopped = True
            if self.database.error and not self._error_seen_on_close:
                self._database_error(self.database.error)
                self.connection_note.setText("保存に失敗しました。確認後、もう一度閉じてください。")
            else:
                self.close()

    def closeEvent(self, event):
        if self._stopped:
            event.accept()
        else:
            event.ignore()
            if not self._closing:
                self._closing = True
                self._error_seen_on_close = self._save_failed
                self.saved.setEnabled(False)
                if self.history:
                    self.history.close()
                self.rounds.engine.pause()
                self.rounds.setEnabled(False)
                self.rounds.refresh()
                self.connection_note.setText("通信を終了し、残りの記録を保存しています…")
                self._refresh_controls()
                self._controller.shutdown()
