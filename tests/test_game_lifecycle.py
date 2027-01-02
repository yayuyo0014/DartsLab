import csv
import queue
import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch

from experiments.companion.analysis_runtime import AnalysisRuntime
from experiments.companion.game_lifecycle import FrameStamp, GameLifecycle
from experiments.companion.header_frames import BannerEvent, GameHeader, HeaderFrame, parse_banner

EMPTY = GameHeader(None, None, None)
MENU = GameHeader(None, None, None, "menu_like")


class LifecycleTest(unittest.TestCase):
    def setUp(self):
        self.tracker = GameLifecycle()
        self.seq = 0
        self.now = 0
        self.events = []

    def frame(self, header=EMPTY, banner=None, *, generation=1, display_id=66, seconds=0.8):
        self.seq += 1
        self.now += round(seconds * 1e9)
        stamp = FrameStamp(1700000000000 + self.now // 1_000_000, self.now, self.seq,
                           display_id, generation)
        events = self.tracker.observe(header, banner, stamp)
        self.events.extend(events)
        return events

    def header(self, number, mode="701", limit=15, **kwargs):
        return self.frame(GameHeader(mode, number, limit), **kwargs)

    def stable(self, number, mode="701", limit=15, **kwargs):
        return self.header(number, mode, limit, **kwargs) + self.header(number, mode, limit, **kwargs)

    def banner(self, kind, number=None, **kwargs):
        return self.frame(banner=BannerEvent(kind, number), **kwargs)

    def test_start_requires_two_complete_raw_headers(self):
        self.assertEqual(self.header(1), [])
        self.assertEqual(self.frame(GameHeader("701", None, None)), [])
        self.assertEqual(self.header(1), [])
        event, = self.header(1)
        self.assertEqual((event.kind, event.status, event.round), ("start", "observed", 1))
        self.assertEqual(event.stamp.sequence, 3)
        self.assertEqual(self.tracker.started, 1)
        self.assertEqual(self.stable(1), [])

    def test_partial_game_is_not_an_observed_start(self):
        event, = self.stable(6)
        self.assertEqual((event.status, event.start_round), ("partial", 6))
        self.assertIn("途中から", self.tracker.status_text)

    def test_change_never_advances_game(self):
        self.stable(1)
        for _ in range(4):
            self.assertEqual(self.banner("change"), [])
        self.assertEqual(self.tracker.active.round, 1)
        self.assertEqual(self.banner("round", 2), [])
        event, = self.stable(2)
        self.assertEqual((event.kind, event.round), ("round", 2))

    def test_final_round_header_is_not_enough(self):
        self.stable(1, "COUNT-UP", 8)
        self.stable(8, "COUNT-UP", 8)
        self.assertIsNotNone(self.tracker.active)
        event, = self.banner("round_over")
        self.assertEqual((event.kind, event.status, event.reason),
                         ("end", "end_observed", "round_over_final"))
        self.assertEqual(self.banner("round_over"), [])
        self.assertEqual(self.stable(8, "COUNT-UP", 8), [])
        self.assertEqual(self.tracker.ended, 1)
        retry, = self.stable(1, "COUNT-UP", 8)
        self.assertEqual(retry.reason, "retry")
        self.assertNotEqual(event.game_id, retry.game_id)

    def test_final_round_banner_is_supporting_evidence(self):
        self.stable(14)
        self.banner("round", 15)
        end, = self.banner("round_over")
        self.assertEqual(end.reason, "round_over_final")
        self.assertEqual(end.round, 14)  # last actual confirmed header, no invented 15

    def test_early_end_candidates_exact_and_repeated(self):
        for text, kind in (("GAME SHOT", "game_shot"), ("GAME OVER", "game_over"), ("FINISH", "finish")):
            self.assertEqual(parse_banner(text), BannerEvent(kind))
            self.assertIsNone(parse_banner(text+" NOW"))
            self.tracker = GameLifecycle()
            self.stable(2)
            candidate, = self.banner(kind)
            self.assertEqual(candidate.kind, "end_candidate")
            end, = self.banner(kind)
            self.assertEqual((end.kind, end.status, end.stamp),
                             ("end", "end_observed", candidate.stamp))

    def test_end_candidate_then_menu(self):
        self.stable(2)
        candidate, = self.banner("game_shot")
        self.frame(MENU)
        self.frame(MENU)
        end, = self.frame(MENU)
        self.assertEqual((end.status, end.reason, end.stamp),
                         ("end_observed", "game_shot_then_menu", candidate.stamp))

    def test_round_over_early_requires_more_evidence(self):
        self.stable(2)
        event, = self.banner("round_over")
        self.assertEqual(event.kind, "end_candidate")
        self.assertIsNotNone(self.tracker.active)

    def test_false_end_candidate_followed_by_play(self):
        self.stable(2)
        self.banner("game_shot")
        for _ in range(9):
            self.header(2)
        self.assertIsNone(self.tracker.pending_end)
        self.assertIsNotNone(self.tracker.active)
        self.assertEqual(self.tracker.ended, 0)

    def test_round_progress_cancels_false_finish(self):
        self.stable(2)
        self.banner("game_shot")
        self.stable(3)
        self.assertIsNone(self.tracker.pending_end)
        self.frame(MENU)
        self.frame(MENU)
        menu, = self.frame(MENU)
        self.assertEqual(menu.kind, "menu_candidate")
        self.assertEqual(self.tracker.interrupted, 0)
        self.assertEqual(self.tracker.stop()[0].status, "interrupted")

    def test_unknown_frames_never_finish_game(self):
        self.stable(2)
        game_id = self.tracker.active.id
        for _ in range(30):
            self.frame(seconds=2)
        self.stable(2)
        self.assertEqual(self.tracker.active.id, game_id)
        self.assertEqual(self.tracker.started, 1)

    def test_menu_short_then_game(self):
        self.stable(1)
        self.frame(MENU)
        self.frame(MENU)
        self.stable(1)
        self.assertEqual(self.tracker.started, 1)
        self.assertEqual(self.tracker.interrupted, 0)

    def test_sustained_menu_then_same_game_retry(self):
        first, = self.stable(1)
        self.frame(MENU)
        self.frame(MENU)
        menu, = self.frame(MENU)
        self.assertEqual((menu.kind, menu.status), ("menu_candidate", "uncertain"))
        self.banner("round", 1)
        end, retry = self.stable(1)
        self.assertEqual((end.kind, end.status, end.reason), ("end", "interrupted", "menu"))
        self.assertEqual(retry.reason, "retry")
        self.assertNotEqual(first.game_id, retry.game_id)

    def test_same_mode_round_reset(self):
        first, = self.stable(1)
        self.stable(7)
        self.header(1)  # isolated misread
        self.stable(7)
        self.assertEqual(self.tracker.started, 1)
        self.assertEqual(self.stable(1), [])  # two misreads alone do not restart
        self.banner("round", 1)
        end, retry = self.stable(1)
        self.assertEqual((end.game_id, end.status, end.reason), (first.game_id, "interrupted", "round_reset"))
        self.assertEqual(retry.reason, "retry")
        self.assertNotEqual(first.game_id, retry.game_id)

    def test_other_mode_new_game(self):
        first, = self.stable(1)
        self.header(1, "501")
        self.stable(1)
        self.assertEqual(self.tracker.started, 1)
        self.assertEqual(self.stable(1, "STANDARD CRICKET"), [])
        for _ in range(3):
            self.frame(MENU)
        self.banner("round", 1)
        end, retry = self.stable(1, "STANDARD CRICKET")
        self.assertEqual((end.game_id, end.status), (first.game_id, "interrupted"))
        self.assertEqual(retry.mode, "STANDARD CRICKET")

    def test_reported_case_53_numeric_flips_during_same_game(self):
        self.stable(1, "COUNT-UP", 8)
        self.stable(8, "COUNT-UP", 8)
        self.banner("finish")
        self.banner("finish")
        original, = self.stable(1, "501", 15)
        for i in range(53):
            observed = "901" if i % 2 == 0 else "501"
            number = 1 + i * 14 // 52
            self.stable(number, observed, 15)
            self.assertEqual(self.tracker.active.id, original.game_id)
            self.assertEqual(self.tracker.active.mode, "501")
            self.assertEqual(self.tracker.active.round, number)
            self.assertEqual(self.tracker.presentation_header(GameHeader(observed, number, 15)).mode, "501")
        self.assertEqual((self.tracker.started, self.tracker.ended, self.tracker.interrupted), (2, 1, 0))
        self.banner("round_over")
        self.assertEqual((self.tracker.started, self.tracker.ended, self.tracker.interrupted), (2, 2, 0))

    def test_numeric_title_errors_do_not_prevent_round_confirmation(self):
        self.stable(1, "501", 15)
        self.header(2, "901")
        event, = self.header(2, "501")
        self.assertEqual((event.kind, event.mode, event.round), ("round", "501", 2))
        self.stable(3, "901")
        self.assertEqual(self.tracker.active.round, 3)
        self.assertEqual(self.tracker.presentation_header(GameHeader("901", 3, 15)),
                         GameHeader("501", 3, 15))
        self.stable(4, "901", 5)
        self.assertEqual(self.tracker.active.round, 3)
        self.assertIsNone(self.tracker.presentation_header(GameHeader("901", 4, 5)).round)

    def test_real_901_game_not_globally_mapped_to_501(self):
        self.stable(1, "901")
        self.stable(2, "501")
        self.assertEqual((self.tracker.active.mode, self.tracker.active.round), ("901", 2))
        self.assertEqual(self.tracker.started, 1)

    def test_bust_neither_ends_nor_advances(self):
        self.stable(1, "501")
        self.banner("game_shot")
        self.banner("bust")
        self.assertIsNone(self.tracker.pending_end)
        self.stable(1, "901")
        self.assertEqual((self.tracker.active.mode, self.tracker.active.round), ("501", 1))
        self.assertEqual((self.tracker.started, self.tracker.ended, self.tracker.interrupted), (1, 0, 0))

    def test_menu_like_overlay_cannot_split_active_game(self):
        self.stable(2, "501")
        original = self.tracker.active.id
        for _ in range(10):
            self.frame(MENU)
        self.assertIn("メニュー候補", self.tracker.status_text)
        self.stable(2, "901")
        self.assertEqual(self.tracker.active.id, original)
        self.assertFalse(self.tracker.menu_seen)
        self.assertEqual((self.tracker.started, self.tracker.interrupted), (1, 0))

    def test_menu_and_wrong_title_on_round_one_no_split(self):
        self.stable(1, "501")
        for _ in range(3):
            self.frame(MENU)
        self.stable(1, "901")
        self.assertEqual((self.tracker.active.mode, self.tracker.started), ("501", 1))

    def test_real_menu_and_new_round_one_start(self):
        self.stable(7, "501")
        for _ in range(3):
            self.frame(MENU)
        end, start = self.stable(1, "901")
        self.assertEqual((end.mode, end.reason, start.mode), ("501", "menu", "901"))
        self.assertEqual(self.tracker.started, 2)

    def test_numeric_misread_after_finish_does_not_reopen(self):
        self.stable(15, "501")
        self.banner("round_over")
        self.assertEqual(self.stable(15, "901"), [])
        self.assertEqual(self.tracker.started, 1)

    def test_same_mode_after_early_end_no_stale_reopen_at_round_one(self):
        self.stable(1)
        self.banner("game_shot")
        self.banner("game_shot")
        self.assertEqual(self.stable(1), [])
        self.banner("round", 1)
        retry, = self.stable(1)
        self.assertEqual(retry.reason, "retry")

    def test_reconnection_never_ends_same_game(self):
        self.stable(3)
        game_id = self.tracker.active.id
        gap, = self.tracker.gap()
        self.assertEqual(gap.kind, "gap")
        self.assertEqual(self.tracker.gap(), [])
        self.assertEqual(self.banner("round_over", generation=2), [])
        resume, = self.stable(3, generation=2)
        self.assertEqual((resume.kind, resume.game_id), ("resume", game_id))
        self.assertEqual(self.tracker.started, 1)

    def test_capture_context_change_does_not_join_games(self):
        self.stable(1)
        end, = self.header(4, generation=2, display_id=67)
        start, = self.header(4, generation=2, display_id=67)
        self.assertEqual(end.reason, "capture_context_changed")
        self.assertEqual(start.status, "partial")
        self.assertNotEqual(start.game_id, end.game_id)

    def test_candidate_does_not_survive_gap_and_duplicate_frame(self):
        self.header(1)
        stamp = self.tracker.last_stamp
        self.assertEqual(self.tracker.observe(GameHeader("701", 1, 15), None, stamp), [])
        self.tracker.gap()
        self.assertEqual(self.header(1, generation=2), [])
        self.assertEqual(self.header(1, generation=2)[0].kind, "start")

    def test_stop_does_not_fabricate_pixel_end_time(self):
        self.stable(1)
        e, = self.tracker.stop()
        self.assertEqual((e.kind, e.status, e.reason, e.stamp), ("end", "interrupted", "receiver_stopped", None))
        self.assertEqual(e.csv_row()[-5:], ("",)*5)
        self.assertEqual(self.tracker.stop(), [])

    def test_header_candidate_not_confirmed_across_long_gap(self):
        self.header(1)
        self.assertEqual(self.header(1, seconds=6), [])
        self.assertEqual(self.header(1)[0].kind, "start")


class LifecycleRuntimeTest(unittest.TestCase):
    def test_runtime_csv_boundaries_and_original_raw_header(self):
        with tempfile.TemporaryDirectory() as directory:
            runtime = None
            messages = []
            def emit(kind, value):
                messages.append((kind, value))
                if kind == "game_status" and "終了検知 1" in value:
                    runtime.stop_event.set()
            runtime = AnalysisRuntime(emit, engine="fake", data_dir=Path(directory))
            runtime.paths = {k: Path(directory)/f"{k}.csv" for k in ("header", "games")}
            runtime.frames = queue.Queue()
            readings = [(GameHeader("COUNT-UP", 1, 8), None, 50)]*2 + [
                (GameHeader("COUNT-UP", 8, 8), None, 50)]*2 + [(EMPTY, BannerEvent("round_over"), 50)]
            for i in range(1, len(readings)+1):
                runtime.frames.put((0, HeaderFrame(i, 1000+i*800, i*800_000_000, 66, 1920, 1080, 403, 157, b"")))
            with patch("experiments.companion.analysis_runtime.check_tesseract"), \
                 patch("experiments.companion.analysis_runtime.recognize_frame", side_effect=readings):
                runtime._ocr()
            with runtime.paths["games"].open(encoding="utf-8-sig", newline="") as f:
                rows = list(csv.DictReader(f))
            self.assertEqual([r["event"] for r in rows], ["start", "round", "end"])
            self.assertEqual([r["frame_sequence"] for r in rows], ["1", "3", "5"])
            self.assertEqual(len({r["game_id"] for r in rows}), 1)
            self.assertEqual(rows[-1]["status"], "end_observed")
            with runtime.paths["header"].open(encoding="utf-8-sig", newline="") as f:
                raw = list(csv.DictReader(f))
            self.assertEqual(len(raw), 5)
            self.assertEqual(raw[-1]["banner_kind"], "round_over")
            self.assertEqual(raw[0]["pixel_elapsed_ns"], "800000000")

    def test_runtime_preserves_raw_ocr_but_displays_locked_game(self):
        with tempfile.TemporaryDirectory() as directory:
            messages = []
            runtime = None
            def emit(kind, value):
                messages.append((kind, value))
                if kind == "game_status" and "終了検知 1" in value:
                    runtime.stop_event.set()
            runtime = AnalysisRuntime(emit, engine="fake", data_dir=Path(directory))
            runtime.paths = {k: Path(directory)/f"{k}.csv" for k in ("header", "games")}
            runtime.frames = queue.Queue()
            readings = [(GameHeader("501", 1, 15), None, 50)]*2 + [
                (GameHeader("901", 15, 15), None, 50),
                (GameHeader("501", 15, 15), None, 50),
                (EMPTY, BannerEvent("round_over"), 50)]
            for i in range(1, len(readings)+1):
                runtime.frames.put((0, HeaderFrame(i, 1000+i*800, i*800_000_000, 66, 1920, 1080, 403, 157, b"")))
            with patch("experiments.companion.analysis_runtime.check_tesseract"), \
                 patch("experiments.companion.analysis_runtime.recognize_frame", side_effect=readings):
                runtime._ocr()
            with runtime.paths["header"].open(encoding="utf-8-sig", newline="") as f:
                raw = list(csv.DictReader(f))
            self.assertEqual(raw[2]["mode_candidate"], "901")
            self.assertEqual([v[0].mode for k,v in messages if k == "header"], ["501"]*4)
            with runtime.paths["games"].open(encoding="utf-8-sig", newline="") as f:
                games = list(csv.DictReader(f))
            self.assertEqual([r["event"] for r in games], ["start", "round", "end"])
            self.assertEqual({r["mode"] for r in games}, {"501"})

    def test_failure_to_open_game_csv_does_not_stop_raw_ocr(self):
        with tempfile.TemporaryDirectory() as directory:
            messages = []
            runtime = None
            def emit(kind, value):
                messages.append((kind, value))
                if kind == "header":
                    runtime.stop_event.set()
            runtime = AnalysisRuntime(emit, engine="fake", data_dir=Path(directory))
            # A directory in place of the file makes the exclusive open fail.
            games = Path(directory)/"games.csv"
            games.mkdir()
            runtime.paths = {"header": Path(directory)/"header.csv", "games": games}
            runtime.frames.put((0, HeaderFrame(1, 1000, 800_000_000, 66, 1920, 1080, 403, 157, b"")))
            with patch("experiments.companion.analysis_runtime.check_tesseract"), \
                 patch("experiments.companion.analysis_runtime.recognize_frame",
                       return_value=(GameHeader("701", 1, 15), None, 50)):
                runtime._ocr()
            self.assertTrue(any(k == "game_status" and "保存失敗" in v for k,v in messages))
            with runtime.paths["header"].open(encoding="utf-8-sig", newline="") as f:
                self.assertEqual(len(list(csv.DictReader(f))), 1)



if __name__ == "__main__":
    unittest.main()
