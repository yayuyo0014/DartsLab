import unittest
from dataclasses import replace

from app.core.events import CHANGE_CODE, EventKind, SEGMENTS, decode_notification, manual_event
from app.core.rounds import ChangeMode, CloseReason, RoundEngine, SECOND


class RoundTests(unittest.TestCase):
    def setUp(self):
        self.now = 0
        self.engine = RoundEngine(lambda: self.now)

    def send(self, code=80, *, source="ble"):
        event = decode_notification(bytes((0xA2, 3, code, 0, 0)), monotonic_ns=self.now, source=source)
        self.engine.accept(event)
        return event

    def miss(self):
        self.engine.accept(replace(manual_event(EventKind.MISS), monotonic_ns=self.now))

    def triple(self):
        for _ in range(3):
            self.send()
            self.now += SECOND

    def test_three_identical_hits_lock_and_auto_at_exact_deadline(self):
        e = self.engine
        self.triple()
        self.assertEqual(e.mode, ChangeMode.BOTH)
        self.assertEqual(e.deadline_ns, 5 * SECOND)
        self.assertTrue(e.locked)
        fourth = self.send(1)
        self.assertEqual(e.inputs[-1], (fourth, "入力ロック"))
        self.miss()
        self.assertEqual(len(e.current.throws), 3)
        self.assertEqual(e.current.score, 180)
        self.now = 5 * SECOND - 1
        self.assertFalse(e.tick())
        self.now += 1
        self.assertTrue(e.tick())
        self.assertEqual(e.completed[0].closed_by, CloseReason.AUTO)
        self.assertFalse(e.tick())
        self.assertFalse(e.locked)
        self.send(CHANGE_CODE)
        self.assertEqual(e.number, 2)
        self.send()
        self.assertIsNone(e.timings(2)[0].interval_ns)

    def test_manual_wins_and_old_deadline_cannot_change_again(self):
        e = self.engine
        self.triple()
        self.now = e.deadline_ns
        self.send(CHANGE_CODE)
        self.send(CHANGE_CODE)
        self.send(20)
        self.now += 10 * SECOND
        self.assertFalse(e.tick())
        self.assertEqual(e.number, 2)
        self.assertEqual(e.completed[0].closed_by, CloseReason.MANUAL)
        self.assertEqual(e.current.score, 20)

    def test_delayed_delivery_on_both_sides_of_deadline(self):
        e = self.engine
        self.triple()
        late = decode_notification(bytes.fromhex("a20350004b"), monotonic_ns=e.deadline_ns - 1)
        self.now = e.deadline_ns
        self.send(20)
        self.assertEqual(e.number, 2)
        e.accept(late)
        self.assertEqual(e.current.score, 20)
        self.assertEqual(e.inputs[-1], (late, "境界前の通知"))

    def test_mode_and_wait_changes_while_locked(self):
        e = self.engine
        e.configure(ChangeMode.MANUAL, 1, 10)
        self.triple()
        self.now += 100 * SECOND
        self.assertFalse(e.tick())
        self.send(CHANGE_CODE)
        self.assertEqual(e.number, 2)
        e.configure(ChangeMode.AUTO, 5, 10)
        self.triple()
        self.send(CHANGE_CODE)
        self.assertTrue(e.locked)
        self.assertFalse(e.tick())
        e.configure(ChangeMode.BOTH, 1, 10)
        self.assertTrue(e.tick())
        self.assertEqual(e.number, 3)
        for invalid in (0, -1, float("inf"), float("nan")):
            with self.assertRaises(ValueError):
                e.configure(ChangeMode.AUTO, invalid, 1)
            with self.assertRaises(ValueError):
                e.configure(ChangeMode.AUTO, 1, invalid)

    def test_short_turns_order_unknown_and_zero_ignored(self):
        e = self.engine
        self.send(CHANGE_CODE)
        self.send(83)
        self.send(CHANGE_CODE)
        self.assertEqual(e.number, 1)
        for n in (1, 2):
            for _ in range(n):
                self.send(20)
            self.send(CHANGE_CODE)
            turn = e.get_round(n)
            self.assertFalse(turn.order_known)
            self.assertEqual(turn.score, n * 20)
            self.assertEqual(len(turn.throws), 3)
            for dart in turn.throws[n:]:
                self.assertIsNone(dart.event)
                self.assertEqual(dart.name, "MISS")
            for timing in e.timings(n):
                self.assertIn("順序不明", timing.excluded)
                self.assertIsNone(timing.interval_ns)
                self.assertIsNone(timing.elapsed_ns)

    def test_past_edit_reorders_without_creating_timestamps(self):
        e = self.engine
        first = self.send()
        self.now += SECOND
        second = self.send(20)
        self.send(CHANGE_CODE)
        self.triple()
        before, active, deadline = e.completed[0], e.current, e.deadline_ns
        e.edit(1, [(0, SEGMENTS[60]), (2, None), (1, SEGMENTS[20])], order_known=True)
        self.assertEqual(e.completed[0].score, 60)
        self.assertTrue(e.completed[0].order_known)
        self.assertEqual([d.event for d in e.completed[0].throws], [first, None, second])
        self.assertEqual(first.segment.name, "T20")
        self.assertEqual(e.inputs[0][0].raw, first.raw)
        self.assertEqual(e.corrections[0].before, before)
        self.assertEqual(e.corrections[0].after, e.completed[0])
        self.assertEqual(before.score, 80)
        self.assertEqual(e.current, active)
        self.assertEqual(e.deadline_ns, deadline)
        times = e.timings(1)
        self.assertIsNone(times[1].elapsed_ns)
        self.assertEqual(times[2].elapsed_ns, SECOND)
        self.assertTrue(all(t.rhythm_ns is None for t in times))

    def test_miss_insertion_and_invalid_edit_is_atomic(self):
        e = self.engine
        self.send()
        self.send(20)
        e.edit(1, [(0, SEGMENTS[80]), (None, None), (1, SEGMENTS[20])], order_known=True)
        self.assertTrue(e.locked)
        self.assertEqual(e.current.throws[1].name, "MISS")
        self.assertIn("未計測", e.timings(1)[2].excluded)
        self.send(CHANGE_CODE)
        for slots in ([], [(0, None)] * 3, [(3, None)] * 3, [(None, None)] * 4):
            with self.assertRaises(ValueError):
                e.edit(1, slots, order_known=True)
        self.assertEqual(len(e.corrections), 1)
        self.assertEqual(e.completed[0].score, 80)

    def test_undo_reopens_completed_turn_and_breaks_interval(self):
        e = self.engine
        self.triple()
        self.send(CHANGE_CODE)
        e.undo()
        self.assertEqual(e.number, 1)
        self.assertEqual(e.current.score, 120)
        self.assertIsNone(e.deadline_ns)
        self.send(1)
        self.assertEqual(e.current.score, 121)
        self.assertIsNone(e.timings(1)[2].interval_ns)
        self.assertIn("取消・順序変更", e.timings(1)[2].excluded)
        self.assertIsNone(e.timings(1)[2].rhythm_ns)
        self.assertEqual(e.corrections[0].operation, "取消")
        e.undo()
        self.now += 5 * SECOND
        self.assertFalse(e.tick())
        self.assertFalse(e.locked)

    def test_elapsed_and_inclusive_threshold_reanalyzed_without_rescoring(self):
        e = self.engine
        self.send()
        self.now += 9_999_000_000
        self.send()
        self.now += 10 * SECOND
        self.send()
        self.send(CHANGE_CODE)
        first, second, third = e.timings(1)
        self.assertEqual(first.elapsed_ns, 0)
        self.assertIsNone(first.interval_ns)
        self.assertEqual(second.rhythm_ns, 9_999_000_000)
        self.assertEqual(third.elapsed_ns, 19_999_000_000)
        self.assertEqual(third.interval_ns, 10 * SECOND)
        self.assertIn("閾値以上", third.excluded)
        self.assertIsNone(third.rhythm_ns)
        e.configure(ChangeMode.BOTH, 3, 11)
        self.assertEqual(e.timings(1)[2].rhythm_ns, 10 * SECOND)
        self.assertEqual(e.completed[0].score, 180)

    def test_manual_miss_has_operation_time_only(self):
        e = self.engine
        self.send()
        self.now += SECOND
        self.miss()
        self.now += SECOND
        self.send()
        self.assertTrue(e.current.order_known)
        self.assertEqual(e.current.score, 120)
        miss = e.current.throws[1]
        self.assertEqual(miss.event.monotonic_ns, SECOND)
        self.assertIsNone(miss.observed_ns)
        for t in e.timings(1)[1:]:
            self.assertIsNone(t.interval_ns)
            self.assertIn("未計測", t.excluded)

    def test_pause_and_disconnection_freeze_remaining_time(self):
        e = self.engine
        self.triple()
        e.pause()
        self.now += 5 * SECOND
        self.assertFalse(e.tick())
        e.disconnect()
        e.resume()
        self.assertTrue(e.paused)
        e.reconnect()
        self.send(CHANGE_CODE)
        self.send()
        self.assertTrue(e.paused)
        self.assertEqual(e.number, 1)
        e.resume()
        self.assertEqual(e.deadline_ns, self.now + 2 * SECOND)
        self.now += 2 * SECOND
        self.assertTrue(e.tick())

    def test_events_during_pause_and_delayed_until_resume(self):
        e = self.engine
        self.send()
        e.disconnect()
        self.now += SECOND
        delayed = self.send(1)
        self.send(CHANGE_CODE)
        e.reconnect()
        self.now += SECOND
        e.resume()
        e.accept(delayed)
        self.send()
        self.assertEqual(len(e.current.throws), 2)
        timing = e.timings(1)[1]
        self.assertIn("一時停止", timing.excluded)
        self.assertIn("切断", timing.excluded)
        self.assertIsNone(timing.rhythm_ns)
        self.now += SECOND
        self.send()
        self.assertEqual(e.timings(1)[2].rhythm_ns, SECOND)

    def test_unknown_source_switch_and_clock_reversal(self):
        e = self.engine
        self.now = SECOND
        self.send()
        self.send(83)
        self.now -= 1
        self.send()
        self.send(source="simulator")
        times = e.timings(1)
        self.assertIn("不明通知", times[1].excluded)
        self.assertIn("時刻逆転", times[1].excluded)
        self.assertIn("入力源変更", times[2].excluded)
        self.assertEqual(e.current.score, 180)

    def test_early_end_never_pads_unused_darts(self):
        e = self.engine
        for reason in (CloseReason.BUST, CloseReason.FINISH):
            self.send()
            e.end_early(reason)
            self.assertEqual(e.completed[-1].closed_by, reason)
            self.assertEqual(len(e.completed[-1].throws), 1)
            self.assertTrue(e.completed[-1].order_known)
            self.assertFalse(e.locked)
