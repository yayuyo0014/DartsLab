"""Small diagnostic state, not the eventual game/turn state machine."""
from dataclasses import dataclass
from .events import EventKind, InputEvent


@dataclass(frozen=True)
class DiagnosticReading:
    hits: int
    interval_seconds: float | None


class DiagnosticTracker:
    def __init__(self):
        self.clear()

    def clear(self) -> None:
        self.hits = 0
        self.reset_timing()

    def reset_timing(self) -> None:
        self._previous: InputEvent | None = None

    def accept(self, event: InputEvent) -> DiagnosticReading:
        if event.kind != EventKind.HIT:
            # Unknown input could conceal a lost hit; never bridge it.
            self.reset_timing()
            return DiagnosticReading(self.hits, None)
        self.hits += 1
        previous = self._previous
        self._previous = event
        delta = None
        if previous is not None and previous.source == event.source:
            ns = event.monotonic_ns - previous.monotonic_ns
            if ns >= 0:
                delta = ns / 1_000_000_000
        return DiagnosticReading(self.hits, delta)
