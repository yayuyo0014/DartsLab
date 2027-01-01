"""Presentation-only smoothing of OCR and board CHANGE notifications."""
from __future__ import annotations

from dataclasses import dataclass

from experiments.companion.header_frames import GameHeader


@dataclass(frozen=True)
class HeaderView:
    header: GameHeader | None
    status: str


class HeaderDisplay:
    # Keep a confirmed snapshot through brief animation/transfer gaps.
    # These are display thresholds, NOT game/round transition rules.
    HOLD_SECONDS = 8.0
    CHANGE_SECONDS = 3.0

    def __init__(self):
        self.reset()

    def reset(self):
        self.header = None
        self.confirmed_at = None
        self.latest_confirmed = False
        self.elapsed_ms = None
        self.change_at = None

    def observe(self, reading: GameHeader, confirmed: GameHeader | None,
                elapsed_ms: int, now: float):
        self.elapsed_ms = elapsed_ms
        self.latest_confirmed = confirmed == reading and reading.complete
        if self.latest_confirmed:
            self.header = reading
            self.confirmed_at = now

    def interrupted(self):
        # A missing frame or OCR error may be temporary. Do not refresh the
        # last-confirmed timestamp or turn a gap into a game end event.
        self.latest_confirmed = False
        self.elapsed_ms = None

    def board_change(self, now: float):
        self.change_at = now

    def view(self, now: float) -> HeaderView:
        fresh = (self.confirmed_at is not None
                 and now - self.confirmed_at < self.HOLD_SECONDS)
        header = self.header if fresh else None
        if header is None:
            status = "ゲーム画面の認識待ち（2回連続確認）"
        elif self.latest_confirmed:
            status = "ゲーム画面を確認済み"
        else:
            status = "直前の確認値を表示中・再認識待ち"
        if self.elapsed_ms is not None and fresh:
            status = f"PC OCR {self.elapsed_ms}ms　|　{status}"
        if self.change_at is not None and now - self.change_at < self.CHANGE_SECONDS:
            status += "　|　CHANGE通知（ボード）"
        return HeaderView(header, status)
