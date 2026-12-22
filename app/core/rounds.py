"""Three-dart turns. No Qt, BLE, game rules or storage dependencies."""
from dataclasses import dataclass, replace
from datetime import datetime, timezone
from enum import StrEnum
from math import isfinite
from time import perf_counter_ns
from typing import Callable

from .events import EventKind, InputEvent, Segment

SECOND = 1_000_000_000


class ChangeMode(StrEnum):
    BOTH = "both"
    AUTO = "auto"
    MANUAL = "manual"


class CloseReason(StrEnum):
    AUTO = "auto"
    MANUAL = "manual"
    BUST = "bust"
    FINISH = "finish"


@dataclass(frozen=True)
class Dart:
    segment: Segment | None  # None means MISS. Unused slots have no Dart.
    event: InputEvent | None = None
    sequence: int | None = None
    breaks_before: frozenset[str] = frozenset()
    input_no: int | None = None  # Includes ignored notifications, unlike sequence.
    inferred: bool = False

    @property
    def name(self):
        return self.segment.name if self.segment else "MISS"

    @property
    def source(self):
        if self.event:
            return self.event.source
        return "inferred" if self.inferred else "manual"

    @property
    def observed_ns(self):
        if self.segment and self.event and self.event.kind == EventKind.HIT:
            return self.event.monotonic_ns
        return None


@dataclass(frozen=True)
class Round:
    throws: tuple[Dart, ...] = ()
    order_known: bool = True
    closed_by: CloseReason | None = None

    @property
    def score(self):
        # Diagnostic sum only. Game-specific scoring belongs to the caller.
        return sum(d.segment.score for d in self.throws if d.segment)


@dataclass(frozen=True)
class Correction:
    number: int
    operation: str
    before: Round
    after: Round
    created_at: datetime


@dataclass(frozen=True)
class Timing:
    elapsed_ns: int | None
    interval_ns: int | None
    excluded: frozenset[str]

    @property
    def rhythm_ns(self):
        return None if self.excluded else self.interval_ns


def analyze(round_: Round, threshold_ns: int) -> tuple[Timing, ...]:
    """Derive timing from observed endpoints. Never estimate a missing time."""
    result = []
    for i, dart in enumerate(round_.throws):
        if not round_.order_known:
            result.append(Timing(None, None, frozenset({"順序不明"})))
            continue
        first = round_.throws[0]
        now = dart.observed_ns
        elapsed = interval = None
        if now is not None and first.observed_ns is not None and now >= first.observed_ns:
            if first.event.source == dart.event.source:
                elapsed = now - first.observed_ns
        reasons = set(dart.breaks_before)
        if not i:
            reasons.add("初投")
        else:
            prev = round_.throws[i - 1]
            if now is None or prev.observed_ns is None:
                reasons.add("未計測")
            elif prev.event.source != dart.event.source:
                reasons.add("入力源変更")
            elif now < prev.observed_ns:
                reasons.add("時刻逆転")
            elif prev.sequence is None or dart.sequence != prev.sequence + 1:
                # A removed observation must not create a new measured interval.
                reasons.add("取消・順序変更")
            else:
                interval = now - prev.observed_ns
                if interval >= threshold_ns:
                    reasons.add("閾値以上")
        result.append(Timing(elapsed, interval, frozenset(reasons)))
    return tuple(result)


@dataclass(frozen=True)
class RoundUpdate:
    """Immutable changes belonging to one operation, safe to hand to another thread."""
    action: str
    occurred_at: datetime
    monotonic_ns: int
    number: int
    threshold_ns: int
    turns: tuple[tuple[int, Round], ...]
    notification: tuple[int, InputEvent, str] | None = None
    correction: Correction | None = None


class RoundEngine:
    """One active turn and immutable completed turns, numbered from one."""

    def __init__(self, clock=perf_counter_ns, *, round_limit: int | None = None,
                 on_update: Callable[[RoundUpdate], None] | None = None):
        self.round_limit = round_limit
        self._on_update = on_update
        self._clock = clock
        self.completed: list[Round] = []
        self.current = Round()
        self.inputs: list[tuple[InputEvent, str]] = []
        self.corrections: list[Correction] = []
        self._sequence = 0
        self._breaks: set[str] = set()
        self._accept_from = 0
        self._locked_at: int | None = None
        self._paused_at: int | None = None
        self.disconnected = False
        self.configure(ChangeMode.BOTH, 3, 10)

    def _publish(self, action, *, turns=(), notification=None, correction=None):
        if self._on_update is not None:
            self._on_update(RoundUpdate(
                action, datetime.now(timezone.utc), self._clock(),
                turns[0][0] if turns else self.number, self.threshold_ns,
                turns, notification, correction,
            ))

    @property
    def number(self):
        return len(self.completed) + 1

    @property
    def finished(self):
        return self.round_limit is not None and len(self.completed) >= self.round_limit

    @property
    def paused(self):
        return self._paused_at is not None

    @property
    def locked(self):
        return len(self.current.throws) == 3

    def configure(self, mode: ChangeMode, wait_seconds: float, threshold_seconds: float):
        if not all(isfinite(t) and t > 0 for t in (wait_seconds, threshold_seconds)):
            raise ValueError("時間には正の値を指定してください")
        self.mode = ChangeMode(mode)
        self.wait_ns = round(wait_seconds * SECOND)
        self.threshold_ns = round(threshold_seconds * SECOND)

    def get_round(self, number: int) -> Round:
        if not 1 <= number <= self.number:
            raise ValueError("ラウンド番号が範囲外です")
        return self.current if number == self.number else self.completed[number - 1]

    def timings(self, number: int) -> tuple[Timing, ...]:
        return analyze(self.get_round(number), self.threshold_ns)

    @property
    def deadline_ns(self):
        if self._locked_at is None or self.mode == ChangeMode.MANUAL or self.paused:
            return None
        return self._locked_at + self.wait_ns

    def tick(self) -> bool:
        """One live deadline: stale UI timer callbacks cannot advance a new turn."""
        deadline = self.deadline_ns
        if deadline is None or self._clock() < deadline:
            return False
        self._close(CloseReason.AUTO, deadline)
        self._publish("change:auto", turns=((self.number - 1, self.completed[-1]),))
        return True

    def pause(self):
        if not self.paused:
            self._paused_at = self._clock()
            self._breaks.add("一時停止")
            self._publish("pause")

    def disconnect(self):
        if self.disconnected:
            return
        self.pause()
        self.disconnected = True
        self._breaks.add("切断")
        self._publish("disconnect")

    def reconnect(self):
        action = "reconnect" if self.disconnected else "connect"
        self.disconnected = False  # Explicit resume still required.
        self._publish(action)

    def resume(self):
        if not self.paused or self.disconnected:
            return
        now = self._clock()
        if self._locked_at is not None:
            self._locked_at += now - self._paused_at
        self._accept_from = now
        self._paused_at = None
        self._publish("resume")

    def accept(self, event: InputEvent, *, source_ready: bool = True) -> str:
        """Keep every notification, including rejected ones, with its disposition."""
        previous, before = self.number, self.current
        outcome = self._apply(event) if source_ready else "入力元未接続"
        self.inputs.append((event, outcome))
        # A late timer can close one turn and accept a hit in the next atomically.
        turns = ()
        action = "input"
        if self.number != previous:
            closed = self.completed[-1]
            turns = ((previous, closed),)
            action = f"change:{closed.closed_by.value}"
        if self.current is not before and self.current.throws:
            turns += ((self.number, self.current),)
        self._publish(action, turns=turns, notification=(len(self.inputs), event, outcome))
        return outcome

    def _apply(self, event):
        if self.finished:
            return "終了済み"
        if self.paused:
            return "切断中" if self.disconnected else "一時停止中"
        if event.monotonic_ns < self._accept_from:
            return "境界前の通知"
        if event.kind == EventKind.CHANGE:
            if not self.current.throws:
                return "0投"
            if self.mode == ChangeMode.AUTO:
                return "自動のみ"
            self._close(CloseReason.MANUAL, event.monotonic_ns)
            return "進行"
        if event.kind == EventKind.UNKNOWN or (event.kind == EventKind.HIT and event.segment is None):
            self._breaks.add("不明通知")
            return "不明通知"
        # A hit may arrive before the UI has polled an expired deadline.
        deadline = self.deadline_ns
        if deadline is not None and event.monotonic_ns >= deadline:
            self._close(CloseReason.AUTO, deadline)
            if self.finished:
                return "終了済み"
        if self.locked:
            return "入力ロック"
        self._sequence += 1
        dart = Dart(event.segment, event, self._sequence, frozenset(self._breaks), len(self.inputs) + 1)
        self._breaks.clear()
        self.current = replace(self.current, throws=self.current.throws + (dart,))
        if self.locked:
            self._locked_at = event.monotonic_ns
        return "記録"

    def end_early(self, reason: CloseReason):
        if reason not in (CloseReason.BUST, CloseReason.FINISH) or not self.current.throws or self.paused:
            raise ValueError("早期終了できません")
        self._close(reason, self._clock())
        self._publish(f"change:{reason.value}", turns=((self.number - 1, self.completed[-1]),))

    def _close(self, reason, boundary):
        turn = self.current
        if reason == CloseReason.MANUAL and not self.locked:
            missing = (Dart(None, inferred=True),) * (3 - len(turn.throws))
            turn = Round(turn.throws + missing, order_known=False)
        self.completed.append(replace(turn, closed_by=reason))
        self.current = Round()
        self._locked_at = None
        self._accept_from = boundary
        self._breaks.clear()

    def edit(self, number: int, slots: list[tuple[int | None, Segment | None]], *, order_known: bool):
        """Slots pair the original zero-based index (None for insertion) with a new value."""
        if self.finished and number == self.number:
            raise ValueError("最終ラウンドを超えています")
        before = self.get_round(number)
        if len(slots) > 3 or (before.closed_by and len(slots) != len(before.throws)):
            raise ValueError("確定ラウンドの投数は変更できません")
        used = set()
        throws = []
        for index, segment in slots:
            if index is None:
                throws.append(Dart(segment))
            else:
                if not 0 <= index < len(before.throws) or index in used:
                    raise ValueError("元の投球番号が不正です")
                used.add(index)
                original = before.throws[index]
                throws.append(replace(original, segment=segment, inferred=original.inferred and segment is None))
        after = Round(tuple(throws), order_known or not throws, before.closed_by)
        if before != after:
            self._record_edit(number, "訂正", before, after)

    def undo(self):
        """Undo the last dart, reopening the preceding turn if necessary."""
        if not self.current.throws and not self.completed:
            return
        number = self.number if self.current.throws else self.number - 1
        before = self.get_round(number)
        if before.closed_by:
            self.completed.pop()
        after = Round(before.throws[:-1], before.order_known or len(before.throws) == 1)
        self._record_edit(number, "取消", before, after)

    def _record_edit(self, number, operation, before, after):
        correction = Correction(number, operation, before, after, datetime.now(timezone.utc))
        self.corrections.append(correction)
        if number < self.number:
            self.completed[number - 1] = after
        else:
            self._replace_current(before, after)
        self._publish("correction", turns=((number, after),), correction=correction)

    def _replace_current(self, before, after):
        # Ignore queued notifications captured before the edit unlocked input.
        if before.closed_by or len(before.throws) == 3:
            self._accept_from = self._clock()
        self.current = after
        if not self.locked:
            self._locked_at = None
        elif self._locked_at is None:
            self._locked_at = self._paused_at if self.paused else self._clock()
