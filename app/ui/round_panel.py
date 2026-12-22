"""Live turn, settings and correction controls for the diagnostic window."""
from time import perf_counter_ns

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox, QComboBox, QDialog, QDialogButtonBox, QDoubleSpinBox, QFormLayout,
    QFrame, QGridLayout, QHBoxLayout, QLabel, QPushButton, QVBoxLayout,
)

from app.core.events import EventKind, SEGMENTS, manual_event
from app.core.rounds import ChangeMode, RoundEngine, SECOND


def timing_text(timing):
    def seconds(value):
        return "—" if value is None else f"{value / SECOND:.3f}秒"

    reason = "・".join(sorted(timing.excluded))
    return (f"初投から {seconds(timing.elapsed_ns)}  /  間隔 {seconds(timing.interval_ns)}"
            + (f"  ({reason})" if reason else ""))


class RoundEditor(QDialog):
    """Keep source indices attached to their rows even when changing order."""

    def __init__(self, engine, parent):
        super().__init__(parent)
        self.setWindowTitle("投球の訂正")
        self.engine = engine
        layout = QVBoxLayout(self)
        self.number = QComboBox()
        for n in range(len(engine.completed) if engine.finished else engine.number, 0, -1):
            turn = engine.get_round(n)
            state = "進行中" if n == engine.number else "終了"
            order = "" if turn.order_known else " • 順序不明"
            self.number.addItem(f"ラウンド {n}   /   {turn.score} 点   /   {state}{order}", n)
        if not engine.finished and not engine.current.throws and engine.completed:
            self.number.setCurrentIndex(1)
        layout.addWidget(self.number)
        self.summary = QLabel()
        layout.addWidget(self.summary)
        layout.addWidget(QLabel("変更前の投球と時間 • ↑で並べ替え。ラウンドを選び直すと未保存の変更は破棄されます。"))
        self.grid = QGridLayout()
        layout.addLayout(self.grid)
        self.rows = []
        self.known = QCheckBox("上から順に投球順が確定している")
        layout.addWidget(self.known)
        note = "保存すると結果を再計算します。" if engine.finished else "編集後は内容を確認して「再開」を押してください。"
        layout.addWidget(QLabel("保存は選択中のラウンドのみ。" + note))
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Save | QDialogButtonBox.StandardButton.Cancel)
        buttons.button(QDialogButtonBox.StandardButton.Save).setText("保存")
        buttons.button(QDialogButtonBox.StandardButton.Cancel).setText("キャンセル")
        buttons.accepted.connect(self._save)
        buttons.rejected.connect(self.reject)
        layout.addWidget(buttons)
        self.number.currentIndexChanged.connect(self._load)
        self._load()

    def _load(self):
        number = self.number.currentData()
        for _, choice, detail in self.rows:
            self.grid.removeWidget(choice)
            self.grid.removeWidget(detail)
            choice.deleteLater()
            detail.deleteLater()
        self.rows.clear()
        turn = self.engine.get_round(number)
        self.summary.setText(f"変更前  {turn.score} 点  •  " + ("順序確定" if turn.order_known else "順序不明（仮の並び）"))
        self.known.setChecked(turn.order_known)
        times = self.engine.timings(number)
        for i in range(3):
            choice = QComboBox()
            if not turn.closed_by:
                choice.addItem("— 未投 / 取消 —", -1)
            choice.addItem("MISS", 0)
            for code, segment in SEGMENTS.items():
                choice.addItem(segment.name, code)
            if i < len(turn.throws):
                dart = turn.throws[i]
                choice.setCurrentIndex(choice.findData(dart.segment.code if dart.segment else 0))
                detail = QLabel(f"{dart.name}   {timing_text(times[i])}")
                self.rows.append((i, choice, detail))
            else:
                choice.setEnabled(not turn.closed_by)
                self.rows.append((None, choice, QLabel("未使用" if turn.closed_by else "未投")))
            if i and not self.grid.itemAtPosition(i, 2):
                up = QPushButton("↑")
                up.clicked.connect(lambda checked=False, row=i: self._move(row))
                self.grid.addWidget(up, i, 2)
        self._place_rows()

    def _move(self, i):
        self.rows[i - 1], self.rows[i] = self.rows[i], self.rows[i - 1]
        self._place_rows()

    def _place_rows(self):
        for i, (_, choice, detail) in enumerate(self.rows):
            self.grid.addWidget(choice, i, 0)
            self.grid.addWidget(detail, i, 1)

    def _save(self):
        slots = []
        for index, choice, _ in self.rows:
            code = choice.currentData()
            if choice.isEnabled() and code != -1:
                slots.append((index, SEGMENTS.get(code)))
        self.engine.edit(self.number.currentData(), slots, order_known=self.known.isChecked())
        self.accept()


class RoundPanel(QFrame):
    manual_input = Signal(object)
    timing_reset = Signal()

    def __init__(self, settings, *, on_update=None):
        super().__init__()
        self.setObjectName("panel")
        self.engine = RoundEngine(on_update=on_update)
        self.settings = settings
        layout = QVBoxLayout(self)
        header = QHBoxLayout()
        self.title = QLabel()
        self.title.setObjectName("sectionTitle")
        self.status = QLabel()
        self.options = QPushButton("設定")
        header.addWidget(self.title)
        header.addStretch()
        header.addWidget(self.status)
        header.addWidget(self.options)
        layout.addLayout(header)
        shots = QHBoxLayout()
        self.positions = []
        for _ in range(3):
            value = QLabel()
            value.setAlignment(Qt.AlignmentFlag.AlignCenter)
            value.setObjectName("dart")
            shots.addWidget(value, 1)
            self.positions.append(value)
        layout.addLayout(shots)
        self.detail = QLabel()
        self.detail.setProperty("muted", True)
        self.detail.setWordWrap(True)
        layout.addWidget(self.detail)
        actions = QHBoxLayout()
        self.miss = QPushButton("MISS")
        self.change = QPushButton("チェンジ")
        self.change.setObjectName("primary")
        self.undo = QPushButton("取消")
        self.undo.setToolTip("末尾の1投を取り消します。現在0投なら前のラウンドに戻ります。")
        self.edit = QPushButton("履歴・訂正")
        self.pause = QPushButton("一時停止")
        for button in (self.miss, self.change, self.undo, self.edit, self.pause):
            actions.addWidget(button)
        layout.addLayout(actions)
        self.miss.clicked.connect(lambda: self.manual_input.emit(manual_event(EventKind.MISS)))
        self.change.clicked.connect(lambda: self.manual_input.emit(manual_event(EventKind.CHANGE)))
        self.pause.clicked.connect(self._toggle_pause)
        self.undo.clicked.connect(self._undo)
        self.edit.clicked.connect(self._edit)
        self.options.clicked.connect(self._settings)
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._tick)
        self.engine.configure(
            ChangeMode(settings.value("round/mode", "both", type=str)),
            settings.value("round/wait", 3.0, type=float),
            settings.value("round/threshold", 10.0, type=float),
        )
        self.refresh()

    def _settings(self):
        dialog = QDialog(self)
        dialog.setWindowTitle("ラウンド設定")
        form = QFormLayout(dialog)
        mode = QComboBox()
        for name, value in (("併用", ChangeMode.BOTH), ("自動のみ", ChangeMode.AUTO), ("手動のみ", ChangeMode.MANUAL)):
            mode.addItem(name, value.value)
        mode.setCurrentIndex(mode.findData(self.engine.mode.value))
        form.addRow("チェンジ", mode)
        wait, threshold = QDoubleSpinBox(), QDoubleSpinBox()
        for control, caption, ns in ((wait, "自動チェンジまで", self.engine.wait_ns),
                                     (threshold, "リズム除外（以上）", self.engine.threshold_ns)):
            control.setRange(0.1, 3600)
            control.setDecimals(1)
            control.setSingleStep(0.1)
            control.setSuffix(" 秒")
            control.setValue(ns / SECOND)
            form.addRow(caption, control)
        buttons = QDialogButtonBox(QDialogButtonBox.StandardButton.Ok | QDialogButtonBox.StandardButton.Cancel)
        buttons.accepted.connect(dialog.accept)
        buttons.rejected.connect(dialog.reject)
        form.addRow(buttons)
        if dialog.exec():
            self.engine.configure(ChangeMode(mode.currentData()), wait.value(), threshold.value())
            self.settings.setValue("round/mode", mode.currentData())
            self.settings.setValue("round/wait", wait.value())
            self.settings.setValue("round/threshold", threshold.value())
            self.refresh()
        dialog.deleteLater()

    def _edit(self):
        self.engine.pause()
        self.timing_reset.emit()
        self.refresh()
        dialog = RoundEditor(self.engine, self)
        dialog.exec()
        dialog.deleteLater()
        self.refresh()

    def _undo(self):
        self.engine.undo()
        self.timing_reset.emit()
        self.refresh()

    def _toggle_pause(self):
        if self.engine.paused:
            self.engine.resume()
        else:
            self.engine.pause()
        self.timing_reset.emit()
        self.refresh()

    def _tick(self):
        if self.engine.tick():
            self.timing_reset.emit()
            self.refresh()
        else:
            self._status()

    def _status(self):
        engine = self.engine
        deadline = engine.deadline_ns
        if engine.disconnected:
            text = "停止中 • 再接続後に再開"
        elif engine.paused:
            text = "一時停止中"
        elif deadline is not None:
            text = f"チェンジ待機  {max(0, deadline - perf_counter_ns()) / SECOND:.1f} 秒"
        elif engine.locked:
            text = "手動チェンジ待ち"
        else:
            text = {ChangeMode.AUTO: "自動のみ", ChangeMode.MANUAL: "手動のみ", ChangeMode.BOTH: "併用"}[engine.mode]
        self.status.setText(text)

    def refresh(self):
        engine = self.engine
        turn = engine.current
        self.title.setText(f"ラウンド {engine.number}    {turn.score} 点")
        for i, label in enumerate(self.positions):
            dart = turn.throws[i] if i < len(turn.throws) else None
            prefix = str(i + 1) if turn.order_known else "?"
            label.setText(f"{prefix}   {dart.name if dart else '—'}")
        if turn.throws:
            self.detail.setText(timing_text(engine.timings(engine.number)[-1]))
        elif engine.completed:
            last = engine.completed[-1]
            order = "" if last.order_known else "（順序不明）"
            self.detail.setText(f"前回 {last.score} 点{order}   " + "  /  ".join(d.name for d in last.throws))
        else:
            self.detail.setText("3投で入力ロック • 時間は受信時刻から計測")
        self.miss.setEnabled(not engine.paused and not engine.locked)
        self.change.setEnabled(not engine.paused and bool(turn.throws) and engine.mode != ChangeMode.AUTO)
        self.undo.setEnabled(bool(turn.throws or engine.completed))
        self.pause.setEnabled(not engine.disconnected)
        self.pause.setText("再開" if engine.paused else "一時停止")
        self._status()
        if engine.deadline_ns is None:
            self.timer.stop()
        elif not self.timer.isActive():
            self.timer.start()
