import unittest
from datetime import datetime, timezone

from app.core.diagnostics import DiagnosticTracker
from app.core.events import EventKind, SEGMENTS, decode_notification, simulate


class DecoderTests(unittest.TestCase):
    def test_real_packets(self):
        observed = {
            "a20352004c": "INNER BULL",
            "a20351004b": "OUTER BULL",
            "a20314004b": "S20 内側",
            "a20350004b": "T20",
            "a2033c004a": "D20",
        }
        for packet, name in observed.items():
            with self.subTest(packet=packet):
                event = decode_notification(bytes.fromhex(packet))
                self.assertEqual(event.kind, EventKind.HIT)
                self.assertEqual(event.segment.name, name)
                self.assertEqual(event.raw.hex(), packet)

    def test_change_and_a1(self):
        self.assertEqual(decode_notification(bytes.fromhex("a20354004b")).kind, EventKind.CHANGE)
        self.assertEqual(decode_notification(bytes.fromhex("a103500000")).segment.name, "T20")

    def test_all_segments_and_scores(self):
        self.assertEqual(len(SEGMENTS), 82)
        for n in range(1, 21):
            for offset, multiplier in ((0, 1), (20, 1), (40, 2), (60, 3)):
                self.assertEqual(simulate(n + offset).segment.score, n * multiplier)
        self.assertEqual(simulate(0x51).segment.score, 50)
        self.assertEqual(simulate(0x52).segment.score, 50)

    def test_unknown_not_miss(self):
        for packet in ("", "a203", "ff03500000", "a204500000", "a203530000", "a203000000"):
            event = decode_notification(bytes.fromhex(packet))
            self.assertEqual(event.kind, EventKind.UNKNOWN)
            self.assertIsNone(event.segment)
            self.assertTrue(event.reason)

    def test_exact_time_retained(self):
        stamp = datetime(2026, 12, 22, 1, 2, 3, 456000, tzinfo=timezone.utc)
        event = decode_notification(bytes.fromhex("a20352004c"), received_at=stamp, monotonic_ns=123456789)
        self.assertEqual(event.monotonic_ns, 123456789)
        self.assertEqual(event.received_at, stamp)

    def test_simulator_invalid_code(self):
        with self.assertRaises(ValueError):
            simulate(0x53)


class DiagnosticTests(unittest.TestCase):
    @staticmethod
    def event(code, t, source="ble"):
        return decode_notification(bytes((0xA2, 3, code, 0, 0)), source=source, monotonic_ns=t)

    def test_equal_hits_not_deduped(self):
        tracker = DiagnosticTracker()
        self.assertIsNone(tracker.accept(self.event(0x52, 1)).interval_seconds)
        second = tracker.accept(self.event(0x52, 2_500_000_001))
        self.assertEqual(second.hits, 2)
        self.assertAlmostEqual(second.interval_seconds, 2.5)

    def test_reset_at_boundary(self):
        tracker = DiagnosticTracker()
        tracker.accept(self.event(0x52, 1))
        tracker.accept(self.event(0x54, 2))
        self.assertIsNone(tracker.accept(self.event(0x52, 3)).interval_seconds)
        self.assertIsNone(tracker.accept(self.event(0x52, 4, "simulator")).interval_seconds)
        tracker.reset_timing()
        self.assertIsNone(tracker.accept(self.event(0x52, 5)).interval_seconds)

    def test_unknown_and_backward_clock(self):
        tracker = DiagnosticTracker()
        tracker.accept(self.event(0x52, 10))
        tracker.accept(self.event(0x53, 11))
        self.assertIsNone(tracker.accept(self.event(0x52, 12)).interval_seconds)
        self.assertIsNone(tracker.accept(self.event(0x52, 1)).interval_seconds)
        self.assertEqual(tracker.hits, 3)
        tracker.clear()
        self.assertEqual(tracker.hits, 0)


if __name__ == "__main__":
    unittest.main()
