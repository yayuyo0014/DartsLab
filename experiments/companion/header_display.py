"""Presentation-only smoothing of OCR and board CHANGE notifications."""
from __future__ import annotations

from dataclasses import dataclass

from experiments.companion.header_frames import BannerEvent, GameHeader


@dataclass(frozen=True)
class HeaderView:
    header: GameHeader | None
    status: str


@dataclass(frozen=True)
class RoundPreview:
    mode: str
    number: int
    maximum: int
    created_at: float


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

    def verify(self, value, now):
        self.value = self.latest = value
        self.seen_at = now
        self.confirmed = True
        self.pending = None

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
    BANNER_GUARD_SECONDS = 4.0

    def __init__(self, solo_prediction: bool = True):
        self.solo_prediction = solo_prediction
        self.reset()

    def reset(self):
        self.mode = _Field()
        self.round = _Field()
        self.elapsed_ms = None
        self.ocr_at = None
        self.change_at = None
        self.layout_hint = "unknown"
        self.menu_count = 0
        self.last_banner = None
        self.banner_at = None
        self.banner_applied = False
        self.round_guard = None
        self.round_preview = None
        self.change_latched = False
        self.clear_header = None
        self.clear_header_count = 0
        self.reconcile_note = None
        self.reconcile_at = None

    def set_solo_prediction(self, enabled: bool):
        self.solo_prediction = enabled
        if not enabled:
            # The last actual left-header value was never overwritten by the preview.
            self.round_preview = None

    def _reset_clear_header(self):
        self.clear_header = None
        self.clear_header_count = 0

    def _clear_transition(self):
        self.round_guard = None
        self.round_preview = None
        self.change_latched = False
        self._reset_clear_header()
        self.reconcile_note = None
        self.reconcile_at = None

    def _expire(self, now):
        previous = self.mode.value
        self.mode.expire(now, self.HOLD_SECONDS)
        if previous is not None and self.mode.value is None:
            # Do not associate a stale round with an unknown/new mode.
            self.round.clear()
            self._clear_transition()
        self.round.expire(now, self.HOLD_SECONDS)
        if (self.round_preview is not None and
                now - self.round_preview.created_at >= self.HOLD_SECONDS):
            self.round_preview = None

    def observe(self, reading: GameHeader, confirmed: GameHeader | None,
                elapsed_ms: int, now: float):
        # Full-header confirmation is still recorded by the OCR worker.
        # Presentation uses independent field confidence instead.
        self._expire(now)
        self.elapsed_ms = elapsed_ms
        self.ocr_at = now
        self.layout_hint = reading.layout_hint
        if reading.layout_hint == "menu_like" and not reading.complete:
            self._reset_clear_header()
            self.menu_count += 1
            if self.menu_count >= 2:
                # Hide stale display after consecutive menu-like frames.
                # Not a confirmed game-end event.
                self.mode.clear()
                self.round.clear()
                self._clear_transition()
                self.last_banner = None
            else:
                self.mode.gap()
                self.round.gap()
            return
        self.menu_count = 0
        prev_mode = self.mode.value
        self.mode.observe(reading.mode, now)
        if prev_mode != self.mode.value:
            self.round.clear()
            self._clear_transition()
            self.last_banner = None
        round_value = ((reading.round, reading.max_round)
                       if reading.round is not None and reading.max_round is not None else None)
        preview = self.round_preview
        expected_max = (preview.maximum if preview is not None
                        else self.round.value[1] if self.round.value is not None
                        else None)
        # A valid round strip can still be used while the title momentarily
        # fails OCR, if it agrees with the known game's maximum.
        compatible_round = (self.mode.value is not None and round_value is not None
                            and (reading.mode == self.mode.value
                                 or (reading.mode is None and round_value[1] == expected_max)))
        if compatible_round:
            key = (self.mode.value, *round_value)
            if self.clear_header == key:
                self.clear_header_count += 1
            else:
                self.clear_header = key
                self.clear_header_count = 1
            if self.clear_header_count >= 2:
                self.change_latched = False
        else:
            self._reset_clear_header()

        if preview is not None:
            if compatible_round and self.mode.value == preview.mode:
                expected = (preview.number, preview.maximum)
                # A match confirms immediately. A contrary left reading
                # replaces the preview after two clean identical reads,
                # protecting against one erroneous or still-blurred frame.
                if round_value == expected or self.clear_header_count >= 2:
                    self.round.verify(round_value, now)
                    self.round_preview = None
                    self.round_guard = None
                    self.reconcile_note = (
                        f"左上で確認 {round_value[0]}/{round_value[1]}" if round_value == expected
                        else f"仮表示 {expected[0]}/{expected[1]} → {round_value[0]}/{round_value[1]}（左上優先）"
                    )
                    self.reconcile_at = now
                else:
                    self.round.gap()
            else:
                self.round.gap()
            return

        if reading.mode == self.mode.value:
            # Briefly reject a stale header showing the older round after
            # an explicit central ROUND banner. A new game/menu clears this.
            guard = self.round_guard
            if (guard is not None and now < guard[3] and reading.mode == guard[0]
                    and round_value is not None and round_value[1] == guard[2]
                    and round_value[0] < guard[1]):
                self.round.gap()
            else:
                self.round.observe(round_value, now)
        else:
            # Missing or conflicting title must not move the displayed
            # round of a previously recognized game.
            self.round.gap()

    def observe_banner(self, event: BannerEvent, elapsed_ms: int, now: float):
        self._expire(now)
        repeated = (event == self.last_banner and self.banner_at is not None
                    and now - self.banner_at <= self.CHANGE_SECONDS)
        self.elapsed_ms, self.ocr_at = elapsed_ms, now
        self.layout_hint = "banner"
        self.menu_count = 0
        self._reset_clear_header()
        self.mode.gap()
        self.round.gap()
        self.last_banner, self.banner_at = event, now
        self.banner_applied = False

        if event.kind == "change":
            # Screen CHANGE (not the board button) arms exactly once until a
            # normal header has returned. Keep the actual round separate.
            if not self.change_latched:
                self.change_latched = True
                self.reconcile_note = None
                self.reconcile_at = None
                if self.solo_prediction and self.mode.value is not None and self.round.value is not None:
                    current, maximum = self.round.value
                    if current < maximum:
                        self.round_preview = RoundPreview(self.mode.value, current + 1, maximum, now)
                        self.round_guard = None
            return
        if event.kind == "bust":
            # A BUST can precede CHANGE, but is not itself a round advance.
            self.round_preview = None
            self.round_guard = None
            return
        if event.kind in ("round_over", "game_shot", "game_over", "finish"):
            self.round_guard = None
            self.round_preview = None
            self.change_latched = True
            return
        if event.kind != "round" or self.mode.value is None or self.round.value is None:
            return
        if self.round_preview is not None:
            # ROUND n is useful additional evidence, but a CHANGE preview is
            # not final until the normal left header arrives.
            preview = self.round_preview
            current, maximum = self.round.value
            number = event.round
            if number is not None and current <= number <= maximum and (
                    number <= current + 1 or repeated):
                self.round_preview = RoundPreview(preview.mode, number, maximum, preview.created_at)
                self.banner_applied = True
            return
        self.change_latched = True
        current, maximum = self.round.value
        number = event.round
        if number is None or not (current <= number <= maximum):
            return
        # A one-round advance is immediate; a larger forward jump is
        # accepted only after the same banner is seen twice.
        if number > current + 1 and not repeated:
            return
        self.round.value = (number, maximum)
        self.round.seen_at = now
        self.round.latest = self.round.value
        self.round.confirmed = self.round.confirmed if number == current else False
        self.round.pending = None
        self.round_guard = (self.mode.value, number, maximum, now + self.BANNER_GUARD_SECONDS)
        self.banner_applied = True

    def interrupted(self):
        self.mode.gap()
        self.round.gap()
        self.elapsed_ms = None
        self.ocr_at = None
        self.layout_hint = "unknown"
        self.menu_count = 0
        self._clear_transition()
        self.last_banner = None
        self.banner_at = None

    def board_change(self, now: float):
        self.change_at = now

    def view(self, now: float) -> HeaderView:
        self._expire(now)
        mode = self.mode.value
        r = self.round.value or (None, None)
        preview = self.round_preview
        if preview is not None and mode == preview.mode:
            r = (preview.number, preview.maximum)
        header = GameHeader(mode, *r) if mode is not None or r[0] is not None else None
        if self.ocr_at is None or now - self.ocr_at >= self.HOLD_SECONDS:
            status = "新しいOCR結果待ち（Pixelの画像転送状態を確認）"
        elif self.layout_hint == "banner":
            status = "演出中・ゲーム名を維持"
        elif self.layout_hint == "locked_mode":
            status = "認識済みの試合名を保持・OCR候補を再確認中"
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
        if preview is not None:
            status = f"次ラウンド仮表示 {preview.number}/{preview.maximum}・左上で確認待ち"
        if self.elapsed_ms is not None and self.ocr_at is not None:
            profile = {"blue_header": "青帯/複数行OCR", "red_header": "赤帯/数字OCR",
                       "menu_like": "メニュー候補", "banner": "中央演出OCR", "locked_mode": "試合名固定", "unknown": "通常OCR"}.get(self.layout_hint, "通常OCR")
            status = f"PC OCR {self.elapsed_ms}ms　|　{profile}　|　{status}"
        if (self.last_banner is not None and self.banner_at is not None
                and now - self.banner_at < self.CHANGE_SECONDS):
            status += f"　|　画面: {self.last_banner.label}"
            if self.last_banner.kind == "round":
                status += "（即時反映）" if self.banner_applied else "（確認待ち）"
        if (self.reconcile_note is not None and self.reconcile_at is not None
                and now - self.reconcile_at < self.CHANGE_SECONDS):
            status += "　|　" + self.reconcile_note
        if self.change_at is not None and now - self.change_at < self.CHANGE_SECONDS:
            status += "　|　CHANGE通知（ボード）"
        return HeaderView(header, status)
