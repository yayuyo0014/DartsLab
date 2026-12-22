"""Solo count-up rules. A game owns a fresh, bounded RoundEngine."""
from dataclasses import dataclass
from datetime import datetime, timezone
from time import perf_counter_ns
from uuid import uuid4

from app.core.rounds import ChangeMode, Round, RoundEngine, RoundUpdate


@dataclass(frozen=True)
class Score:
    total: int
    throws: int
    bulls: int
    rounds: int
    closed_points: int

    @property
    def bull_rate(self):
        return 100 * self.bulls / self.throws if self.throws else None

    @property
    def average(self):
        return self.closed_points / self.rounds if self.rounds else None


def is_bull(dart):
    return dart.segment is not None and dart.segment.code in (0x51, 0x52)


def score(completed: list[Round], current: Round) -> Score:
    closed = sum(turn.score for turn in completed)
    turns = [*completed, current]
    return Score(closed + current.score, sum(len(t.throws) for t in turns),
                 sum(is_bull(d) for t in turns for d in t.throws), len(completed), closed)


@dataclass(frozen=True)
class GameUpdate:
    game_id: str
    started: datetime
    simulation: bool
    limit: int
    mode: ChangeMode
    wait_ns: int
    status: str
    score: Score
    change: RoundUpdate | None


class CountUp:
    def __init__(self, rounds=8, *, simulation=False, mode=ChangeMode.BOTH, wait=3,
                 threshold=10, on_update=None, clock=perf_counter_ns):
        if type(rounds) is not int or not 1 <= rounds <= 99:
            raise ValueError("ラウンド数は1～99です")
        self.id = uuid4().hex
        self.started = datetime.now(timezone.utc)
        self.simulation = simulation
        self.limit = rounds
        self.abandoned = False
        self._on_update = on_update
        self.engine = RoundEngine(clock, round_limit=rounds, on_update=self._publish)
        self.engine.configure(mode, wait, threshold)
        self._publish(None)

    @property
    def status(self):
        if self.abandoned:
            return "abandoned"
        return "completed" if self.engine.finished else "in_progress"

    @property
    def score(self):
        return score(self.engine.completed, self.engine.current)

    def _publish(self, change):
        if self._on_update:
            self._on_update(GameUpdate(self.id, self.started, self.simulation, self.limit,
                                       self.engine.mode, self.engine.wait_ns, self.status,
                                       self.score, change))

    def accept(self, event, *, source_ready=True):
        if self.status != "in_progress":
            return "終了済み"
        expected = "simulator" if self.simulation else "ble"
        allowed = event.source in ("manual", expected)
        return self.engine.accept(event, source_ready=source_ready and allowed)

    def abandon(self):
        if self.status == "in_progress":
            self.engine.pause()
            self.abandoned = True
            self._publish(None)
