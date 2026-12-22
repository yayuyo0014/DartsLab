"""Transport-independent, immutable dartboard events."""
from dataclasses import dataclass
from datetime import datetime, timezone
from enum import Enum
from time import perf_counter_ns


class EventKind(str, Enum):
    HIT = "hit"
    CHANGE = "change"
    MISS = "miss"
    UNKNOWN = "unknown"


@dataclass(frozen=True)
class Segment:
    code: int
    name: str
    score: int


SEGMENTS: dict[int, Segment] = {}
for number in range(1, 21):
    for offset, name, multiplier in (
        (0, f"S{number} 内側", 1),
        (20, f"S{number} 外側", 1),
        (40, f"D{number}", 2),
        (60, f"T{number}", 3),
    ):
        code = number + offset
        SEGMENTS[code] = Segment(code, name, number * multiplier)
# Diagnostic points use flat bull (both 50). Actual game rules will decide later.
SEGMENTS[0x51] = Segment(0x51, "OUTER BULL", 50)
SEGMENTS[0x52] = Segment(0x52, "INNER BULL", 50)

CHANGE_CODE = 0x54
NOTIFY_UUID = "6e40fff6-b5a3-f393-e0a9-e50e24dcca9e"


@dataclass(frozen=True)
class InputEvent:
    kind: EventKind
    source: str
    raw: bytes
    received_at: datetime
    monotonic_ns: int
    segment: Segment | None = None
    reason: str | None = None


def decode_notification(
    data: bytes | bytearray,
    *,
    source: str = "ble",
    received_at: datetime | None = None,
    monotonic_ns: int | None = None,
) -> InputEvent:
    """Decode observed 5-byte notifications; never infer a missed throw."""
    # Capture time before decoding or UI work, unless callback supplied it.
    clock = perf_counter_ns() if monotonic_ns is None else monotonic_ns
    wall = datetime.now(timezone.utc) if received_at is None else received_at
    raw = bytes(data)

    def event(kind, segment=None, reason=None):
        return InputEvent(kind, source, raw, wall, clock, segment, reason)

    if len(raw) != 5:
        return event(EventKind.UNKNOWN, reason="通知長が5バイトではありません")
    if raw[0] not in (0xA1, 0xA2) or raw[1] != 0x03:
        return event(EventKind.UNKNOWN, reason="未知の通知形式")
    code = raw[2]
    if code == CHANGE_CODE:
        return event(EventKind.CHANGE)
    if code in SEGMENTS:
        return event(EventKind.HIT, SEGMENTS[code])
    return event(EventKind.UNKNOWN, reason=f"未知のセグメント: 0x{code:02X}")


def simulate(code: int) -> InputEvent:
    """Create synthetic notification bytes. No real board connection needed."""
    if code not in SEGMENTS and code != CHANGE_CODE:
        raise ValueError("Unsupported simulated segment")
    return decode_notification(bytes((0xA2, 0x03, code, 0, 0)), source="simulator")


def manual_event(kind: EventKind) -> InputEvent:
    """Time of the button press, never a measured impact time."""
    if kind not in (EventKind.MISS, EventKind.CHANGE):
        raise ValueError("Unsupported manual action")
    clock = perf_counter_ns()
    return InputEvent(kind, "manual", b"", datetime.now(timezone.utc), clock)
