"""Count-up rules, isolated game storage and optional presentation events."""
from pathlib import Path
import sqlite3
import tempfile
import unittest

from app.core.events import CHANGE_CODE, EventKind, SEGMENTS, decode_notification, manual_event, simulate
from app.core.rounds import ChangeMode, SECOND
from app.database.games import GameStore
from app.database.store import open_database
from app.games.count_up import CountUp
from app.games.events import presentation_events


def board(code, ns=None):
    return decode_notification(bytes([0xA2, 3, code, 0, 0x4B]), monotonic_ns=ns)


class CountUpTests(unittest.TestCase):
    def test_default_game_and_final_lock(self):
        game = CountUp()
        self.assertEqual(game.limit, 8)
        self.assertIsNone(game.score.average)
        self.assertIsNone(game.score.bull_rate)
        for i in range(8):
            for code in (81, 82, 80):
                game.accept(board(code))
            self.assertEqual(game.score.total, (i + 1) * 160)
            self.assertEqual(game.status, "in_progress")
            game.accept(board(CHANGE_CODE))
        self.assertEqual(game.status, "completed")
        self.assertEqual(game.score.throws, 24)
        self.assertEqual(game.score.total, 1280)
        self.assertAlmostEqual(game.score.bull_rate, 100 * 16 / 24)
        self.assertEqual(game.score.average, 160)
        self.assertEqual(game.accept(board(80)), "終了済み")
        self.assertEqual(game.engine.accept(board(80)), "終了済み")
        self.assertFalse(game.engine.current.throws)
        with self.assertRaises(ValueError):
            game.engine.edit(9, [(None, SEGMENTS[80])], order_known=True)

    def test_custom_count_pause_manual_miss_and_early_change(self):
        for invalid in (0, -1, 100, 2.5, True):
            with self.assertRaises(ValueError):
                CountUp(invalid)
        game = CountUp(2, mode=ChangeMode.MANUAL)
        game.accept(board(81))
        game.accept(manual_event(EventKind.MISS))
        game.engine.pause()
        game.accept(board(80))
        game.engine.resume()
        game.accept(board(CHANGE_CODE))
        self.assertFalse(game.engine.completed[0].order_known)
        game.accept(board(80))
        self.assertEqual(game.score.average, 50)
        self.assertEqual(game.score.total, 110)
        game.accept(board(CHANGE_CODE))
        self.assertEqual(game.score.average, 55)
        self.assertAlmostEqual(game.score.bull_rate, 100 / 6)

    def test_deadline_hit_never_starts_ninth_or_extra_turn(self):
        updates = []
        for via_timer in (False, True):
            now = 0
            game = CountUp(1, clock=lambda: now, on_update=updates.append)
            for i in range(3):
                game.accept(board(80, i))
            now = 3 * SECOND + 2
            if via_timer:
                self.assertTrue(game.engine.tick())
            else:
                game.accept(board(82, now))
            self.assertFalse(game.engine.tick())
            self.assertEqual(game.score.total, 180)
            self.assertEqual(game.score.throws, 3)
            self.assertEqual(game.status, "completed")
            self.assertFalse(game.engine.current.throws)
        events = [e for update in updates for e in presentation_events(update)]
        self.assertEqual([e.value for e in events if e.kind == "award"], ["180", "180"])
        self.assertEqual(sum(e.kind == "game_end" for e in events), 2)

    def test_events_are_optional_and_edits_do_not_repeat_effects(self):
        updates = []
        game = CountUp(1, on_update=updates.append)
        for code in (81, 82, 81, 80, CHANGE_CODE, CHANGE_CODE):
            game.accept(board(code))
        game.engine.edit(1, [(0, SEGMENTS[20]), (1, SEGMENTS[82]), (2, None)], order_known=True)
        self.assertEqual(game.score.total, 70)
        self.assertAlmostEqual(game.score.bull_rate, 100 / 3)
        events = [e for update in updates for e in presentation_events(update)]
        self.assertEqual([e.kind for e in events], ["hit"] * 3 + ["round_end", "award", "game_end"])
        self.assertEqual(events[4].value, "hat_trick")

    def test_abandon_does_not_pad_or_accept_more_hits(self):
        updates = []
        game = CountUp(on_update=updates.append)
        game.accept(board(20))
        game.abandon()
        game.abandon()
        game.accept(board(80))
        self.assertEqual(game.score.throws, 1)
        self.assertEqual(game.status, "abandoned")
        self.assertEqual(sum(u.status == "abandoned" for u in updates), 1)


class GameStorageTests(unittest.TestCase):
    def setUp(self):
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.path = Path(folder.name) / "games.sqlite3"

    def test_official_only_completed_board_games_and_recovery(self):
        with open_database(self.path, games=True) as db:
            store = GameStore(db)
            mock = CountUp(1, simulation=True, on_update=store.save)
            mock.accept(board(80))
            for code in (80, CHANGE_CODE):
                mock.accept(simulate(code))
            self.assertEqual(mock.score.total, 60)
            quit_game = CountUp(on_update=store.save)
            quit_game.accept(board(80))
            quit_game.abandon()
            game = CountUp(1, on_update=store.save)
            game.accept(simulate(80))
            self.assertEqual(game.score.total, 0)
            game.accept(board(82))
            game.accept(board(CHANGE_CODE))
            unfinished = CountUp(on_update=store.save)
            unfinished.accept(board(20))
        with open_database(self.path, games=True) as db:
            store = GameStore(db)
            self.assertEqual([row["total"] for row in store.recent()], [50])
            statuses = dict(db.execute("SELECT id,status FROM sessions"))
            self.assertEqual(statuses[quit_game.id], "abandoned")
            self.assertEqual(statuses[unfinished.id], "interrupted")
            self.assertEqual(statuses[mock.id], "completed")
            self.assertEqual(db.execute("SELECT count(*) FROM throws").fetchone()[0], 8)
            self.assertFalse(db.execute("PRAGMA foreign_key_check").fetchall())

    def test_result_edit_and_undo_update_db_in_same_transaction(self):
        with open_database(self.path, games=True) as db:
            store = GameStore(db)
            game = CountUp(2, on_update=store.save)
            for code in [80, 80, 80, CHANGE_CODE, 81, 82, 80, CHANGE_CODE]:
                game.accept(board(code))
            self.assertEqual(store.recent()[0]["total"], 340)
            game.engine.edit(1, [(0, SEGMENTS[81]), (1, None), (2, SEGMENTS[80])], order_known=True)
            row = db.execute("SELECT * FROM official_count_up").fetchone()
            self.assertEqual((row["total"], row["throw_count"], row["bull_count"]), (270, 6, 3))
            self.assertEqual(game.score.average, 135)
            game.engine.undo()
            self.assertFalse(store.recent())
            self.assertEqual(game.score.total, 210)
            self.assertEqual(db.execute("SELECT count(*) FROM throws").fetchone()[0], 5)
            for code in [20, CHANGE_CODE]:
                game.accept(board(code))
            self.assertEqual(store.recent()[0]["total"], 230)
            self.assertEqual(db.execute("SELECT count(*) FROM corrections").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT sum(score) FROM throws").fetchone()[0], 230)
            self.assertEqual(db.execute("SELECT raw_payload FROM input_events WHERE input_no=1").fetchone()[0],
                             board(80).raw)

    def test_failed_result_write_cannot_publish_partial_game(self):
        with open_database(self.path, games=True) as db:
            store = GameStore(db)
            game = CountUp(1, on_update=store.save)
            game.accept(board(80))
            db.execute("""CREATE TRIGGER fail BEFORE UPDATE ON games BEGIN
                          SELECT RAISE(ABORT, 'cannot save result'); END""")
            with self.assertRaises(sqlite3.IntegrityError):
                game.accept(board(CHANGE_CODE))
            self.assertEqual(store.recent(), [])
            self.assertEqual(db.execute("SELECT status FROM sessions").fetchone()[0], "in_progress")
            self.assertEqual(db.execute("SELECT count(*) FROM input_events").fetchone()[0], 1)
            self.assertEqual(db.execute("SELECT count(*) FROM throws").fetchone()[0], 1)
