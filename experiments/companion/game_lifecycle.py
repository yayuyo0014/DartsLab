"""Conservative game-boundary observations, independent of display predictions.

All times are Pixel capture times, not actual throw/game start times. The
result is an event log for later reconciliation, not official scores.
"""
from __future__ import annotations

from dataclasses import dataclass
from uuid import uuid4

from experiments.companion.header_frames import BannerEvent, GameHeader


@dataclass(frozen=True)
class FrameStamp:
    epoch_ms: int
    elapsed_ns: int
    sequence: int
    display_id: int
    generation: int


@dataclass
class Game:
    id: str
    mode: str
    start_round: int
    round: int
    maximum: int

    @property
    def context(self):
        return self.mode, self.maximum


@dataclass(frozen=True)
class GameEvent:
    kind: str
    game_id: str
    mode: str
    start_round: int
    round: int
    max_round: int
    status: str
    reason: str
    stamp: FrameStamp | None

    CSV_COLUMNS = ("event", "game_id", "mode", "first_observed_round", "round",
                   "max_round", "status", "reason", "pixel_epoch_ms",
                   "pixel_elapsed_ns", "frame_sequence", "display_id", "generation")

    def csv_row(self):
        stamp = self.stamp
        return (self.kind, self.game_id, self.mode, self.start_round, self.round,
                self.max_round, self.status, self.reason,
                *((stamp.epoch_ms, stamp.elapsed_ns, stamp.sequence, stamp.display_id,
                   stamp.generation) if stamp is not None else ("",) * 5))


class GameLifecycle:
    """Only raw observed headers and banners can create game boundaries.

    Two matching complete headers start a game or establish a new round.
    Sustained menu geometry means an interruption, never a finished result.
    Repeated missing/blurred OCR does not end or create a game.
    """
    MAX_CANDIDATE_GAP_NS = 5_000_000_000
    MENU_MIN_NS = 1_000_000_000
    END_KINDS = {"round_over", "game_shot", "game_over", "finish"}

    def __init__(self):
        self.active: Game | None = None
        self.last_ended: Game | None = None
        self.last_end_status: str | None = None
        self.started = 0
        self.ended = 0
        self.interrupted = 0
        self.last_stamp: FrameStamp | None = None
        self.gapped = False
        self.menu_seen = False
        self.round_one_seen = False
        self.final_banner_seen = False
        self.pending_end: tuple[str, FrameStamp] | None = None
        self.previous = None
        self.first: FrameStamp | None = None
        self.count = 0

    def _clear_candidate(self):
        self.previous = self.first = None
        self.count = 0

    def _candidate(self, key, stamp):
        if (key != self.previous or self.last_stamp is None or
                stamp.elapsed_ns - self.last_stamp.elapsed_ns > self.MAX_CANDIDATE_GAP_NS):
            self.previous, self.first, self.count = key, stamp, 1
        else:
            self.count += 1
        return self.count >= 2

    @staticmethod
    def _event(game, kind, status, reason, stamp):
        return GameEvent(kind, game.id, game.mode, game.start_round, game.round,
                         game.maximum, status, reason, stamp)

    def _begin(self, header, stamp, reason):
        game = Game(uuid4().hex, header.mode, header.round, header.round, header.max_round)
        self.active = game
        self.started += 1
        self.menu_seen = self.round_one_seen = self.final_banner_seen = False
        self.pending_end = None
        self.gapped = False
        return self._event(game, "start", "observed" if game.round == 1 else "partial",
                           reason, stamp)

    def _end(self, status, reason, stamp):
        game = self.active
        self.active = None
        self.last_ended = game
        self.last_end_status = status
        self.menu_seen = self.round_one_seen = self.final_banner_seen = False
        self.pending_end = None
        self.gapped = False
        if status == "end_observed":
            self.ended += 1
        else:
            self.interrupted += 1
        return self._event(game, "end", status, reason, stamp)

    def gap(self, reason="ocr_gap"):
        """An interruption of observation is not a game finish."""
        self._clear_candidate()
        self.pending_end = None
        self.round_one_seen = self.final_banner_seen = False
        if self.active is None or self.gapped:
            return []
        self.gapped = True
        return [self._event(self.active, "gap", "uncertain", reason, None)]

    def stop(self):
        self._clear_candidate()
        if self.active is None:
            return []
        return [self._end("interrupted", "receiver_stopped", None)]

    def _boundary(self, reason, stamp):
        if self.pending_end is not None:
            # An exact end phrase was observed, followed by independent
            # evidence that the previous game is no longer being played.
            kind, first = self.pending_end
            return self._end("end_observed", f"{kind}_then_{reason}", first)
        return self._end("interrupted", reason, stamp)

    def observe(self, reading: GameHeader, banner: BannerEvent | None, stamp: FrameStamp):
        events = []
        old = self.last_stamp
        if old is not None:
            if stamp.generation < old.generation:
                return events
            if stamp.generation == old.generation and stamp.sequence <= old.sequence:
                return events
            if stamp.elapsed_ns < old.elapsed_ns or stamp.display_id != old.display_id:
                if self.active is not None:
                    events.append(self._end("interrupted", "capture_context_changed", None))
                self.last_ended = None
                self.last_end_status = None
                self.menu_seen = self.round_one_seen = False
                self._clear_candidate()
            elif stamp.generation != old.generation:
                events.extend(self.gap("capture_reconnected"))

        if banner is not None:
            self._candidate(("banner", banner.kind, banner.round), stamp)
            self.last_stamp = stamp
            if banner.kind == "round":
                if banner.round == 1:
                    self.round_one_seen = True
                if (self.active is not None and banner.round == self.active.maximum
                        and self.active.round >= self.active.maximum - 1):
                    self.final_banner_seen = True
            if banner.kind in self.END_KINDS and self.active is not None and not self.gapped:
                if (banner.kind == "round_over" and
                        (self.active.round == self.active.maximum or self.final_banner_seen)):
                    events.append(self._end("end_observed", "round_over_final", stamp))
                elif (self.pending_end is not None and self.count >= 2
                      and self.pending_end[0] == banner.kind):
                    events.append(self._end("end_observed", banner.kind + "_repeated", self.pending_end[1]))
                elif self.pending_end is None or self.pending_end[0] != banner.kind:
                    self.pending_end = banner.kind, stamp
                    events.append(self._event(self.active, "end_candidate", "uncertain", banner.kind, stamp))
            return events

        if reading.layout_hint == "menu_like" and not reading.complete:
            self._candidate(("menu",), stamp)
            self.last_stamp = stamp
            if (self.count >= 3 and stamp.elapsed_ns - self.first.elapsed_ns >= self.MENU_MIN_NS):
                if self.active is not None:
                    events.append(self._boundary("menu", self.first))
                self.menu_seen = True
            return events

        if not reading.complete or not (1 <= reading.round <= reading.max_round <= 99):
            self._clear_candidate()
            self.last_stamp = stamp
            return events

        stable = self._candidate(("header", reading.mode, reading.round, reading.max_round), stamp)
        self.last_stamp = stamp
        if not stable:
            return events
        first = self.first
        context = reading.mode, reading.max_round
        game = self.active
        if game is None:
            # A terminal animation may be followed by the final game's old
            # header. Only a new context, menu, or return to R1 establishes
            # another game; arbitrary leftover headers cannot create one.
            old_game = self.last_ended
            if old_game is not None and context == old_game.context and not self.menu_seen:
                if reading.round != 1 or not (old_game.round > 1 or self.round_one_seen):
                    return events
            reason = "first_header" if old_game is None else "next_game"
            if old_game is not None and context == old_game.context and reading.round == 1:
                reason = "retry"
            events.append(self._begin(reading, first, reason))
            return events

        if context != game.context:
            events.append(self._boundary("mode_or_limit_changed", first))
            events.append(self._begin(reading, first, "next_game"))
        elif reading.round == 1 and game.round > 1:
            # Same-mode retry: a return to R1, not merely a CHANGE banner.
            events.append(self._boundary("round_reset", first))
            events.append(self._begin(reading, first, "retry"))
        elif reading.round >= game.round:
            if self.gapped:
                self.gapped = False
                events.append(self._event(game, "resume", "uncertain", "header_returned", first))
            if reading.round > game.round:
                # A confirmed later round is evidence that play continued.
                self.pending_end = None
                game.round = reading.round
                events.append(self._event(game, "round", "observed", "header_confirmed", first))
            # A single possible ending can be a false OCR result. Normal
            # gameplay continuing for 5 seconds overrides that candidate.
            if self.pending_end is not None and stamp.elapsed_ns - self.pending_end[1].elapsed_ns > self.MAX_CANDIDATE_GAP_NS:
                self.pending_end = None
            self.round_one_seen = False
        return events

    @property
    def status_text(self):
        counts = f"開始検知 {self.started} / 終了検知 {self.ended} / 中断 {self.interrupted}"
        if self.active is None:
            if self.last_ended is None:
                return f"試合: 開始待ち　|　{counts}"
            state = "終了検知" if self.last_end_status == "end_observed" else "中断"
            return f"試合: {self.last_ended.mode} {state}・次の試合待ち　|　{counts}"
        game = self.active
        state = "終了候補・確認待ち" if self.pending_end else (
            "画面の再確認待ち" if self.gapped else
            "記録中（途中から）" if game.start_round != 1 else "記録中")
        return f"試合: {game.mode} R{game.round}/{game.maximum} {state}　|　{counts}"
