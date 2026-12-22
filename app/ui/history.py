"""Read-only diagnostic history. The database worker supplies one page at a time."""
from PySide6.QtWidgets import (
    QAbstractItemView, QDialog, QHBoxLayout, QHeaderView, QLabel, QPushButton,
    QTableWidget, QTableWidgetItem, QVBoxLayout,
)

from app.core.rounds import SECOND
from app.database.worker import PAGE_SIZE
from .round_panel import timing_text


STATUS = {"active": "記録中", "closed": "終了", "incomplete": "未完了", "interrupted": "中断"}
SOURCE = {"ble": "実機", "simulator": "模擬", "manual": "手動", "inferred": "補完"}


class SavedHistory(QDialog):
    def __init__(self, worker, engine, parent):
        super().__init__(parent)
        self.worker = worker
        self.engine = engine
        self.offset = 0
        self.setWindowTitle("保存済み履歴 • 診断専用")
        self.resize(980, 550)
        layout = QVBoxLayout(self)
        self.info = QLabel()
        self.info.setWordWrap(True)
        layout.addWidget(self.info)
        self.table = QTableWidget(0, 7)
        self.table.setHorizontalHeaderLabels(["開始日時", "状態", "ラウンド", "順序", "点", "訂正", "投球・入力元・受信時刻"])
        self.table.setEditTriggers(QAbstractItemView.EditTrigger.NoEditTriggers)
        self.table.setSelectionBehavior(QAbstractItemView.SelectionBehavior.SelectRows)
        self.table.setAlternatingRowColors(True)
        self.table.verticalHeader().hide()
        self.table.horizontalHeader().setSectionResizeMode(QHeaderView.ResizeMode.ResizeToContents)
        self.table.horizontalHeader().setStretchLastSection(True)
        layout.addWidget(self.table)
        self.detail = QLabel()
        self.detail.setWordWrap(True)
        self.detail.setMinimumHeight(84)
        layout.addWidget(self.detail)
        actions = QHBoxLayout()
        self.newer = QPushButton("新しい50件")
        self.older = QPushButton("古い50件")
        self.reload = QPushButton("最新に更新")
        actions.addWidget(self.newer)
        actions.addWidget(self.older)
        actions.addStretch()
        actions.addWidget(self.reload)
        layout.addLayout(actions)
        self.newer.clicked.connect(lambda: self.load(max(0, self.offset - PAGE_SIZE)))
        self.older.clicked.connect(lambda: self.load(self.offset + PAGE_SIZE))
        self.reload.clicked.connect(lambda: self.load(0))
        self.table.currentCellChanged.connect(self._select)
        worker.history_loaded.connect(self._display)
        worker.history_failed.connect(self._error)
        worker.failed.connect(self._error)

    def load(self, offset):
        self.info.setText("読み込み中…")
        for button in (self.newer, self.older, self.reload):
            button.setEnabled(False)
        self.threshold = self.engine.threshold_ns
        self.worker.request_history(self.threshold, offset)

    def _error(self, message):
        self.info.setText(f"保存済み履歴を取得できませんでした。{message}")
        self.reload.setEnabled(self.worker.error is None)

    def _display(self, offset, rows):
        self.offset = offset
        self.table.setRowCount(0)
        self.detail.clear()
        more = len(rows) > PAGE_SIZE
        rows = rows[:PAGE_SIZE]
        self.rows = rows
        self.table.setRowCount(len(rows))
        for i, row in enumerate(rows):
            turn = row.turn
            throws = []
            for dart in turn.throws:
                stamp = "未計測"
                if dart.observed_ns is not None:
                    stamp = dart.event.received_at.astimezone().strftime("%H:%M:%S.%f")[:-3]
                throws.append(f"{dart.name}   {SOURCE[dart.source]}   {stamp}")
            values = (row.started.astimezone().strftime("%Y/%m/%d\n%H:%M:%S"),
                      STATUS[row.status], f"{row.number}" + ("" if turn.closed_by else " (途中)"),
                      "確定" if turn.order_known else "不明", turn.score, row.corrections, "\n".join(throws))
            for j, value in enumerate(values):
                self.table.setItem(i, j, QTableWidgetItem(str(value)))
        self.table.resizeRowsToContents()
        self.newer.setEnabled(offset > 0)
        self.older.setEnabled(more)
        self.reload.setEnabled(True)
        if rows:
            self.info.setText(f"新しい順 {offset + 1}～{offset + len(rows)} 件 • 選択行の間隔を表示"
                              f"（現在の除外閾値 {self.threshold / SECOND:g} 秒）")
            self.table.setCurrentCell(0, 0)
        else:
            self.info.setText("表示するラウンドがありません。")

    def _select(self, index):
        if index >= 0:
            row = self.rows[index]
            self.detail.setText("\n".join(
                f"{dart.name}   {timing_text(timing)}"
                for dart, timing in zip(row.turn.throws, row.timings)
            ))
