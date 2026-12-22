"""File-backed integration tests. No user database or Bluetooth hardware needed."""
from contextlib import closing
from dataclasses import replace
import json
from pathlib import Path
import sqlite3
import tempfile
import unittest
from unittest.mock import patch

from app.core.events import CHANGE_CODE, EventKind, SEGMENTS, decode_notification, manual_event
from app.core.rounds import RoundEngine, SECOND
from app.database import schema
from app.database.store import SessionStore, open_database


def hit(code, ns, source="ble"):
    return decode_notification(bytes([0xa2, 3, code, 0, 0x4b]), monotonic_ns=ns, source=source)


class StoreTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "diagnostics.sqlite3"

    def test_raw_notifications_and_effective_throws_are_distinct(self):
        with open_database(self.path) as db:
            store = SessionStore(db)
            engine = RoundEngine(clock=lambda: 0, on_update=store.save)
            raw = [hit(80, 1), hit(83, 2), hit(20, 3), hit(82, 4, "simulator"), hit(80, 5)]
            for event in raw:
                engine.accept(event)
            engine.accept(hit(CHANGE_CODE, 6))
            store.finish()
        with open_database(self.path) as db:
            self.assertEqual(db.execute("PRAGMA foreign_keys").fetchone()[0], 1)
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())
            session = db.execute("SELECT * FROM sessions").fetchone()
            self.assertEqual((session["mode"], session["status"]), ("diagnostic", "closed"))
            inputs = list(db.execute("SELECT * FROM input_events ORDER BY input_no"))
            self.assertEqual(len(inputs), 6)
            self.assertEqual([r["raw_payload"] for r in inputs[:5]], [e.raw for e in raw])
            self.assertEqual(inputs[0]["received_utc"], raw[0].received_at.isoformat())
            self.assertEqual(inputs[1]["disposition"], "不明通知")
            self.assertEqual(inputs[4]["disposition"], "入力ロック")
            darts = list(db.execute("SELECT * FROM throws ORDER BY slot"))
            self.assertEqual([r["input_no"] for r in darts], [1, 3, 4])
            self.assertEqual([r["source"] for r in darts], ["ble", "ble", "simulator"])
            self.assertEqual(sum(r["score"] for r in darts), 130)
            self.assertIn("不明通知", json.loads(darts[1]["excluded_json"]))

    def test_unknown_order_and_manual_miss_have_no_invented_times(self):
        with open_database(self.path) as db:
            store = SessionStore(db)
            engine = RoundEngine(on_update=store.save)
            engine.accept(hit(80, 0))
            engine.accept(hit(CHANGE_CODE, 100))
            engine.accept(manual_event(EventKind.MISS))
            store.finish()
            rows = list(db.execute("SELECT * FROM throws ORDER BY round_no,slot"))
            self.assertEqual([r["position"] for r in rows], [None, None, None, 1])
            self.assertEqual([r["is_miss"] for r in rows], [0, 1, 1, 1])
            self.assertEqual([r["source"] for r in rows], ["ble", "inferred", "inferred", "manual"])
            self.assertEqual([r["observed_ns"] for r in rows], [0, None, None, None])
            self.assertIn("順序不明", json.loads(rows[0]["excluded_json"]))
            self.assertIsNone(rows[1]["input_no"])
            self.assertIsNotNone(rows[3]["input_no"])
            self.assertEqual(store.history(SECOND)[0].status, "incomplete")

    def test_correction_undo_and_original_survive_restart(self):
        with open_database(self.path) as db:
            store = SessionStore(db)
            engine = RoundEngine(clock=lambda: 5, on_update=store.save)
            for n, code in enumerate([80, 20, CHANGE_CODE, 82]):
                engine.accept(hit(code, n))
            engine.edit(1, [(0, SEGMENTS[60]), (2, None), (1, SEGMENTS[20])], order_known=True)
            engine.undo()
            store.finish()
        with open_database(self.path) as db:
            reader = SessionStore(db)
            rows = reader.history(10 * SECOND)
            self.assertEqual(len(rows), 1)
            self.assertEqual(rows[0].turn, engine.completed[0])
            self.assertEqual(rows[0].turn.score, 60)
            self.assertEqual(rows[0].turn.throws[0].event.segment.name, "T20")
            self.assertEqual(rows[0].corrections, 1)
            changes = list(db.execute("SELECT * FROM corrections ORDER BY id"))
            self.assertEqual(len(changes), 2)
            self.assertEqual(json.loads(changes[0]["before_json"])["throws"][0]["segment_code"], 80)
            self.assertEqual(json.loads(changes[0]["after_json"])["throws"][0]["segment_code"], 60)
            self.assertEqual(json.loads(changes[1]["after_json"])["throws"], [])
            self.assertEqual(db.execute("SELECT count(*) FROM input_events").fetchone()[0], 4)

    def test_boundaries_threshold_and_independent_clock_epochs(self):
        with open_database(self.path) as db:
            store = SessionStore(db)
            engine = RoundEngine(clock=lambda: SECOND, on_update=store.save)
            engine.reconnect()
            engine.accept(hit(80, 0))
            engine.disconnect()
            engine.accept(hit(20, SECOND))
            engine.reconnect()
            engine.resume()
            engine.accept(hit(80, 2 * SECOND))
            engine.accept(hit(80, 12 * SECOND))
            store.finish()
        with open_database(self.path) as db:
            reader = SessionStore(db)
            new = RoundEngine(on_update=reader.save)
            new.accept(hit(20, 1))
            by_id = {r.session_id: r for r in reader.history(10 * SECOND)}
            self.assertIsNone(by_id[reader.id].timings[0].interval_ns)
            first = by_id[store.id]
            self.assertEqual(first.status, "incomplete")
            self.assertEqual(first.turn.score, 180)
            self.assertIn("切断", first.timings[1].excluded)
            self.assertIsNone(first.timings[1].rhythm_ns)
            self.assertEqual(first.timings[2].interval_ns, 10 * SECOND)
            self.assertEqual(first.timings[2].elapsed_ns, 12 * SECOND)
            self.assertIsNone(first.timings[2].rhythm_ns)
            updated = {r.session_id: r for r in reader.history(11 * SECOND)}
            self.assertEqual(updated[store.id].timings[2].rhythm_ns, 10 * SECOND)
            self.assertIsNone(updated[store.id].timings[1].rhythm_ns)
            self.assertEqual([r[0] for r in db.execute("SELECT kind FROM timeline_events ORDER BY id")],
                             ["connect", "pause", "disconnect", "reconnect", "resume"])

    def test_auto_change_in_timer_or_next_input(self):
        with open_database(self.path) as db:
            store = SessionStore(db)
            now = 0
            e = RoundEngine(clock=lambda: now, on_update=store.save)
            for t in (0, 1, 2, 6, 7, 8):
                e.accept(hit(20, t * SECOND))
            now = 11 * SECOND
            self.assertTrue(e.tick())
            self.assertEqual([r.turn for r in store.history(SECOND)], e.completed[::-1])
            self.assertEqual(db.execute("SELECT count(*) FROM timeline_events WHERE kind='change:auto'").fetchone()[0], 2)
            e.undo()
            self.assertEqual(store.history(SECOND)[0].turn, e.current)
            self.assertEqual(len(store.history(SECOND)[0].turn.throws), 2)

    def test_failed_write_rolls_back_input_and_turn_replacement(self):
        with open_database(self.path) as db:
            changes = []
            store = SessionStore(db)
            e = RoundEngine(on_update=changes.append)
            e.accept(hit(80, 0))
            e.accept(hit(80, 1))
            store.save(changes[0])
            # Invalid foreign key after inserting a raw event and replacing slot 1.
            invalid = replace(e.current.throws[1], input_no=99)
            bad_turn = replace(e.current, throws=(e.current.throws[0], invalid))
            with self.assertRaises(sqlite3.IntegrityError):
                store.save(replace(changes[1], turns=((1, bad_turn),)))
            self.assertEqual(db.execute("SELECT count(*) FROM input_events").fetchone()[0], 1)
            self.assertEqual(store.history(SECOND)[0].turn.score, 60)
            store.save(changes[1])
            self.assertEqual(store.history(SECOND)[0].turn.score, 120)

    def test_migration_backup_rollback_and_newer_schema_rejected(self):
        with open_database(self.path) as db:
            SessionStore(db).finish()
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
        with patch.object(schema, "MIGRATIONS", (schema.V1, "CREATE TABLE tmp(n); BAD SQL;")):
            with self.assertRaises(sqlite3.OperationalError):
                with open_database(self.path):
                    pass
        backup, = self.path.parent.glob("*-v1-*.sqlite3")
        with closing(sqlite3.connect(backup)) as db:
            self.assertEqual(db.execute("SELECT count(*) FROM sessions").fetchone()[0], 1)
        with open_database(self.path) as db:
            self.assertFalse(db.execute("SELECT 1 FROM sqlite_master WHERE name='tmp'").fetchall())
            self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 1)
        with patch.object(schema, "MIGRATIONS", (schema.V1, "CREATE TABLE next_version(n);")):
            with open_database(self.path) as db:
                self.assertEqual(db.execute("PRAGMA user_version").fetchone()[0], 2)
        with self.assertRaises(ValueError):
            with open_database(self.path):
                pass
