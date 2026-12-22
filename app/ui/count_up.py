"""Home and distance-readable solo scoreboard."""
from datetime import datetime
from time import perf_counter_ns

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QComboBox, QDoubleSpinBox, QFrame, QGridLayout, QHBoxLayout, QLabel, QMessageBox,
    QProgressBar, QPushButton, QSizePolicy, QSpinBox, QVBoxLayout, QWidget,
)

from app.core.events import EventKind, SEGMENTS, manual_event, simulate
from app.core.rounds import ChangeMode, SECOND
from app.games.count_up import CountUp
from app.games.events import presentation_events
from .round_panel import RoundEditor

CENTER = Qt.AlignmentFlag.AlignCenter
AQUA = "#79f2d2"
MUTED = "#a4b9c9"


def text(value, size, color="#eff9f8", *, center=False):
    widget = QLabel(value)
    widget.setStyleSheet(f"font-size: {size}px; color: {color}; font-weight: 650;")
    if center:
        widget.setAlignment(CENTER)
    return widget


def button(caption, action, primary=False):
    widget = QPushButton(caption)
    widget.setMinimumHeight(42)
    if primary:
        widget.setObjectName("primary")
    widget.clicked.connect(action)
    return widget


def card():
    frame = QFrame()
    frame.setObjectName("panel")
    layout = QVBoxLayout(frame)
    layout.setContentsMargins(24, 22, 24, 22)
    layout.setSpacing(14)
    return frame, layout


class Home(QWidget):
    start = Signal()
    diagnostics = Signal()
    fullscreen = Signal()

    def __init__(self, settings):
        super().__init__()
        self.settings = settings
        layout = QVBoxLayout(self)
        layout.setContentsMargins(38, 26, 38, 24)
        head = QHBoxLayout()
        head.addWidget(text("DartsLab", 32))
        head.addStretch()
        self.connection = text("未接続", 16, MUTED)
        head.addWidget(self.connection)
        head.addSpacing(12)
        head.addWidget(button("接続・診断", self.diagnostics.emit))
        head.addWidget(button("全画面  F11", self.fullscreen.emit))
        layout.addLayout(head)
        layout.addStretch()
        body = QHBoxLayout()
        body.setSpacing(18)
        layout.addLayout(body)
        setup, left = card()
        body.addWidget(setup, 3)
        left.addWidget(text("SOLO   /   カウントアップ", 15, AQUA))
        left.addWidget(text("COUNT UP", 52))
        self.summary = text("", 18, MUTED)
        left.addWidget(self.summary)
        grid = QGridLayout()
        grid.setVerticalSpacing(10)
        self.rounds = QSpinBox()
        self.rounds.setRange(1, 99)
        self.rounds.setValue(settings.value("count_up/rounds", 8, type=int))
        self.rounds.setButtonSymbols(QSpinBox.ButtonSymbols.NoButtons)
        self.rounds.setAlignment(CENTER)
        self.rounds.valueChanged.connect(self._summary)
        self._summary()
        self.mode = QComboBox()
        for name, mode in (("併用", "both"), ("自動のみ", "auto"), ("手動のみ", "manual")):
            self.mode.addItem(name, mode)
        self.wait = QDoubleSpinBox()
        self.wait.setRange(0.1, 3600)
        self.wait.setDecimals(1)
        self.wait.setSingleStep(0.1)
        self.wait.setSuffix(" 秒")
        self.mode.currentIndexChanged.connect(lambda: self.wait.setEnabled(self.mode.currentData() != "manual"))
        for row, (title, field) in enumerate((("ラウンド数", self.rounds), ("チェンジ", self.mode),
                                              ("自動まで", self.wait))):
            field.setMinimumHeight(38)
            grid.addWidget(text(title, 16, MUTED), row, 0)
            if field is self.rounds:
                selector = QHBoxLayout()
                selector.addWidget(button("−", self.rounds.stepDown))
                selector.addWidget(self.rounds, 1)
                selector.addWidget(button("＋", self.rounds.stepUp))
                grid.addLayout(selector, row, 1)
            else:
                grid.addWidget(field, row, 1)
        grid.setColumnStretch(1, 1)
        left.addLayout(grid)
        left.addStretch()
        self.play = button("スタート", self.start.emit, True)
        self.play.setStyleSheet("font-size: 20px;")
        self.play.setMinimumHeight(58)
        left.addWidget(self.play)
        recent, right = card()
        body.addWidget(recent, 2)
        right.addWidget(text("RECENT   /   実機", 15, AQUA))
        right.addWidget(text("最近の完走記録", 23))
        self.results = []
        for _ in range(5):
            line = QHBoxLayout()
            info = text("—", 15, MUTED)
            points = text("", 24)
            line.addWidget(info)
            line.addStretch()
            line.addWidget(points)
            self.results.append((info, points))
            right.addLayout(line)
        right.addStretch()
        hint = text("実機は「接続・診断」で接続してから開始。模擬プレイと途中終了は成績に含みません。", 14, MUTED)
        hint.setWordWrap(True)
        right.addWidget(hint)
        layout.addStretch()

    def _summary(self):
        self.summary.setText(f"ソロ   /   {self.rounds.value() * 3} 投   /   両ブル 50 点")

    def load_settings(self):
        self.mode.setCurrentIndex(max(0, self.mode.findData(self.settings.value("round/mode", "both"))))
        self.wait.setValue(self.settings.value("round/wait", 3.0, type=float))

    def show_results(self, rows):
        for i, (info, points) in enumerate(self.results):
            if i < len(rows):
                date, rounds, total = rows[i]
                local = datetime.fromisoformat(date).astimezone()
                info.setText(f"{local:%m/%d %H:%M}   {rounds} R")
                points.setText(f"{total} 点")
            else:
                info.setText("まだ記録がありません" if i == 0 else "—")
                points.clear()


class GamePage(QWidget):
    home = Signal()
    fullscreen = Signal()
    reconnect = Signal()
    presentation = Signal(object)

    def __init__(self, database):
        super().__init__()
        self.database = database
        self.game = None
        self.timer = QTimer(self)
        self.timer.setInterval(50)
        self.timer.timeout.connect(self._tick)
        layout = QVBoxLayout(self)
        layout.setContentsMargins(28, 18, 28, 14)
        layout.setSpacing(10)
        top = QHBoxLayout()
        round_info = QVBoxLayout()
        self.title = text("", 15, AQUA)
        self.round_label = text("", 34)
        round_info.addWidget(self.title)
        round_info.addWidget(self.round_label)
        top.addLayout(round_info)
        top.addStretch()
        self.shots = []
        self.numbers = []
        for i in range(3):
            box = QFrame()
            box.setObjectName("panel")
            col = QVBoxLayout(box)
            col.setSpacing(0)
            number = text(f"0{i+1}", 13, MUTED, center=True)
            self.numbers.append(number)
            col.addWidget(number)
            shot = text("—", 24, AQUA, center=True)
            shot.setMinimumWidth(125)
            col.addWidget(shot)
            top.addWidget(box)
            self.shots.append(shot)
        layout.addLayout(top)
        self.progress = QProgressBar()
        self.progress.setTextVisible(False)
        self.progress.setFixedHeight(5)
        self.progress.setStyleSheet("QProgressBar{background:#263944;border:0} QProgressBar::chunk{background:#60dfbf}")
        layout.addWidget(self.progress)
        self.caption = text("", 21, AQUA, center=True)
        layout.addWidget(self.caption)
        self.total = QLabel("0")
        self.total.setAlignment(CENTER)
        self.total.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Ignored)
        layout.addWidget(self.total, 1)
        self.status = text("", 19, MUTED, center=True)
        layout.addWidget(self.status)
        stats = QHBoxLayout()
        self.values = []
        for name in ("ラウンド得点", "ブル率", "平均点  /  確定ラウンド"):
            box = QFrame()
            box.setObjectName("panel")
            col = QVBoxLayout(box)
            col.setSpacing(0)
            col.addWidget(text(name, 15, MUTED, center=True))
            value = text("—", 32, center=True)
            col.addWidget(value)
            stats.addWidget(box, 1)
            self.values.append(value)
        layout.addLayout(stats)
        self.sim = QWidget()
        row = QHBoxLayout(self.sim)
        row.setContentsMargins(0, 0, 0, 0)
        row.addWidget(text("模擬入力", 15, MUTED))
        self.choice = QComboBox()
        for code in sorted(SEGMENTS):
            self.choice.addItem(SEGMENTS[code].name, code)
        row.addWidget(self.choice, 1)
        self.sim_hit = button("命中", lambda: self.accept(simulate(self.choice.currentData())))
        row.addWidget(self.sim_hit)
        for name, code in (("IN BULL", 82), ("OUT BULL", 81), ("T20", 80), ("S20", 20)):
            row.addWidget(button(name, lambda checked=False, n=code: self.accept(simulate(n))))
        layout.addWidget(self.sim)
        actions = QHBoxLayout()
        self.full = button("全画面", self.fullscreen.emit)
        self.exit = button("途中終了", self._exit)
        self.pause = button("一時停止", self._pause)
        self.connect_board = button("再接続", self.reconnect.emit)
        self.undo = button("取消", self._undo)
        self.edit = button("訂正", self._edit)
        self.miss = button("MISS", lambda: self.accept(manual_event(EventKind.MISS)))
        self.change = button("チェンジ", lambda: self.accept(manual_event(EventKind.CHANGE)), True)
        self.retry = button("リトライ", self._retry, True)
        for widget in (self.full, self.exit, self.pause, self.connect_board, self.undo,
                       self.edit, self.miss, self.change, self.retry):
            actions.addWidget(widget)
        layout.addLayout(actions)

    def start(self, **rules):
        self.rules = rules
        self.started_ns = perf_counter_ns()
        self.game = CountUp(**rules, on_update=self._record)
        self.progress.setRange(0, self.game.limit)
        self.refresh()

    def _record(self, update):
        self.database.save_game(update)
        for event in presentation_events(update):
            self.presentation.emit(event)

    def accept(self, event, *, source_ready=True):
        if event.monotonic_ns < self.started_ns:
            source_ready = False
        self.game.accept(event, source_ready=source_ready)
        self.refresh()

    def _tick(self):
        if self.game.engine.tick():
            self.refresh()
        else:
            self._status()

    def _pause(self):
        engine = self.game.engine
        if engine.paused:
            engine.resume()
        else:
            engine.pause()
        self.refresh()

    def _undo(self):
        self.game.engine.undo()
        self.refresh()

    def _edit(self):
        engine = self.game.engine
        if not engine.finished:
            engine.pause()
        self.refresh()
        dialog = RoundEditor(engine, self)
        dialog.exec()
        dialog.deleteLater()
        self.refresh()

    def _exit(self):
        if not self.game.engine.finished:
            engine = self.game.engine
            was_paused = engine.paused
            engine.pause()
            self.refresh()
            answer = QMessageBox.question(self, "途中終了", "途中記録を保存してホームに戻りますか？",
                                          QMessageBox.StandardButton.Yes | QMessageBox.StandardButton.No,
                                          QMessageBox.StandardButton.No)
            if answer != QMessageBox.StandardButton.Yes:
                if not was_paused:
                    engine.resume()
                self.refresh()
                return
            self.game.abandon()
        self.timer.stop()
        self.home.emit()

    def _retry(self):
        self.start(**self.rules)

    def resizeEvent(self, event):
        super().resizeEvent(event)
        self._size_score()

    def _size_score(self):
        size = min(int(self.height() * .34), int(self.width() * .28),
                   int(self.total.height() * .76))
        self.total.setStyleSheet(f"font-size:{max(60, size)}px; font-weight:800; color:#f2fbfa;")

    def _status(self):
        engine = self.game.engine
        if engine.disconnected:
            value = "ボード切断中   /   再接続してください"
        elif engine.finished:
            value = f"{self.game.limit} ラウンド完走   •   {self.game.score.throws} 投"
        elif engine.paused:
            value = "一時停止中   /   内容を確認して再開"
        elif engine.deadline_ns is not None:
            value = f"チェンジまで  {max(0, engine.deadline_ns - perf_counter_ns()) / SECOND:.1f} 秒"
        elif engine.locked:
            value = "手動チェンジ待ち"
        else:
            value = f"{len(engine.current.throws)+1} 投目   /   3"
        self.status.setText(value)

    def refresh(self):
        game = self.game
        engine = game.engine
        done = engine.finished
        turn = engine.completed[-1] if done else engine.current
        score = game.score
        self.title.setText("COUNT UP    /    " + ("模擬" if game.simulation else "実機"))
        self.caption.setText("RESULT   /   最終スコア" if done else "TOTAL SCORE")
        self.progress.setValue(score.rounds)
        self.round_label.setText(f"R  {min(engine.number, game.limit):02}  /  {game.limit:02}")
        for i, label in enumerate(self.shots):
            name = turn.throws[i].name if i < len(turn.throws) else "—"
            label.setText(name.replace("INNER BULL", "IN BULL").replace("OUTER BULL", "OUT BULL"))
            self.numbers[i].setText(f"0{i+1}" if turn.order_known else "順序不明")
        self.total.setText(str(score.total))
        self.values[0].setText(str(turn.score))
        self.values[1].setText("—" if not score.throws else f"{score.bull_rate:.1f}%")
        self.values[2].setText("—" if not score.rounds else f"{score.average:.1f}")
        self.sim.setVisible(game.simulation and not done)
        self.sim.setEnabled(not engine.paused and not engine.locked)
        self.exit.setText("ホーム" if done else "途中終了")
        self.pause.setText("再開" if engine.paused else "一時停止")
        self.pause.setVisible(not done and not engine.disconnected)
        self.connect_board.setVisible(engine.disconnected)
        self.undo.setEnabled(bool(engine.completed or turn.throws))
        self.retry.setVisible(done)
        self.retry.setEnabled(not engine.disconnected)
        self.miss.setVisible(not done)
        self.miss.setEnabled(not engine.paused and not engine.locked)
        self.change.setVisible(not done)
        self.change.setEnabled(not engine.paused and bool(turn.throws) and engine.mode != ChangeMode.AUTO)
        if engine.deadline_ns is None:
            self.timer.stop()
        elif not self.timer.isActive():
            self.timer.start()
        self._status()
