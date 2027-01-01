"""Presentation-only smoothing of OCR and board CHANGE notifications."""
from __future__ import annotations

from dataclasses import dataclass

from experiments.companion.header_frames import GameHeader


@dataclass(frozen=True)
class HeaderView:
    header: GameHeader | None
    status: str


class _Field:
    """Show the first valid candidate; debounce changes, not initial visibility."""
    def __init__(self):
        self.clear()

    def clear(self):
        self.value = None
        self.seen_at = None
        self.confirmed = False
        self.pending = None
        self.latest = None

    def expire(self, now, hold):
        if self.seen_at is not None and now - self.seen_at >= hold:
            self.clear()

    def gap(self):
        self.latest = None
        self.pending = None

    def observe(self, value, now):
        self.latest = value
        if value is None:
            self.gap()
        elif self.value is None:
            self.value, self.seen_at = value, now
            self.confirmed = False
            self.pending = None
        elif value == self.value:
            self.seen_at = now
            self.confirmed = True
            self.pending = None
        elif value == self.pending:
            self.value, self.seen_at = value, now
            self.confirmed = True
            self.pending = None
        else:
            self.pending = value

    @property
    def current(self):
        return self.value is not None and self.latest == self.value


class HeaderDisplay:
    # These are display thresholds, NOT game/round transition rules.
    HOLD_SECONDS = 8.0
    CHANGE_SECONDS = 3.0

    def __init__(self):
        self.reset()

    def reset(self):
        self.mode = _Field()
        self.round = _Field()
        self.elapsed_ms = None
        self.ocr_at = None
        self.change_at = None
        self.layout_hint = "unknown"
        self.menu_count = 0

    def _expire(self, now):
        previous = self.mode.value
        self.mode.expire(now, self.HOLD_SECONDS)
        if previous is not None and self.mode.value is None:
            # Do not associate a stale round with an unknown/new mode.
            self.round.clear()
        self.round.expire(now, self.HOLD_SECONDS)

    def observe(self, reading: GameHeader, confirmed: GameHeader | None,
                elapsed_ms: int, now: float):
        # Full-header confirmation is still recorded by the OCR worker.
        # Presentation uses independent field confidence instead.
        self._expire(now)
        self.elapsed_ms = elapsed_ms
        self.ocr_at = now
        self.layout_hint = reading.layout_hint
        if reading.layout_hint == "menu_like" and not reading.complete:
            self.menu_count += 1
            if self.menu_count >= 2:
                # Hide stale display after consecutive menu-like frames.
                # Not a confirmed game-end event.
                self.mode.clear()
                self.round.clear()
            else:
                self.mode.gap()
                self.round.gap()
            return
        self.menu_count = 0
        prev_mode = self.mode.value
        self.mode.observe(reading.mode, now)
        if prev_mode != self.mode.value:
            self.round.clear()
        round_value = ((reading.round, reading.max_round)
                       if reading.round is not None and reading.max_round is not None else None)
        if reading.mode == self.mode.value:
            self.round.observe(round_value, now)
        else:
            # Missing or conflicting title must not move the displayed
            # round of a previously recognized game.
            self.round.gap()

    def interrupted(self):
        self.mode.gap()
        self.round.gap()
        self.elapsed_ms = None
        self.ocr_at = None
        self.layout_hint = "unknown"
        self.menu_count = 0

    def board_change(self, now: float):
        self.change_at = now

    def view(self, now: float) -> HeaderView:
        self._expire(now)
        mode = self.mode.value
        r = self.round.value or (None, None)
        header = GameHeader(mode, *r) if mode is not None or r[0] is not None else None
        if self.ocr_at is None or now - self.ocr_at >= self.HOLD_SECONDS:
            status = "新しいOCR結果待ち（Pixelの画像転送状態を確認）"
        elif self.layout_hint == "menu_like":
            status = "メニュー候補・ゲーム画面の認識待ち"
            if header is not None:
                status += "（直前の値を一時保持）"
        elif header is None:
            status = "OCR動作中・文字の認識待ち"
        elif self.mode.pending is not None:
            status = f"直前の値を保持中・ゲーム名候補 {self.mode.pending} を再確認中"
        elif ((mode is not None and not self.mode.current)
              or (r[0] is not None and not self.round.current)):
            status = "直前の読み取り値を表示中・再認識待ち"
        elif mode is None:
            status = "ラウンド候補・ゲーム名の認識待ち"
        elif r[0] is None:
            status = "ゲーム名確認済み" if self.mode.confirmed else "ゲーム名候補"
            status += "・ラウンドの認識待ち"
        elif self.mode.confirmed and self.round.confirmed:
            status = "ゲーム画面を確認済み"
        else:
            status = "ゲーム名・ラウンド候補（再確認中）"
        if self.elapsed_ms is not None and self.ocr_at is not None:
            profile = {"blue_header": "青帯/複数行OCR", "red_header": "赤帯/数字OCR",
                       "menu_like": "メニュー候補", "unknown": "通常OCR"}.get(self.layout_hint, "通常OCR")
            status = f"PC OCR {self.elapsed_ms}ms　|　{profile}　|　{status}"
        if self.change_at is not None and now - self.change_at < self.CHANGE_SECONDS:
            status += "　|　CHANGE通知（ボード）"
        return HeaderView(header, status)
