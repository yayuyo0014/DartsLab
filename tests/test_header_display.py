import unittest

from experiments.companion.header_display import HeaderDisplay
from experiments.companion.header_frames import BannerEvent, GameHeader, HeaderStability, parse_header


class HeaderDisplayTests(unittest.TestCase):
    def setUp(self):
        self.display = HeaderDisplay()
        self.stability = HeaderStability()
        self.a = parse_header("701\n1/15 ROUND")
        self.b = parse_header("701\n2/15 ROUND")
        self.c = parse_header("STANDARD CRICKET\n1/15 ROUND")
        self.blank = parse_header("")

    def observe(self, reading, now):
        self.display.observe(reading, self.stability.accept(reading), 200, now)

    def confirm(self):
        self.observe(self.a, 0)
        self.observe(self.a, 1)

    def test_initial_candidate_is_visible_before_confirmation(self):
        self.observe(self.a, 0)
        self.assertEqual(self.display.view(0).header, self.a)
        self.assertIn("候補", self.display.view(0).status)
        self.observe(self.a, 1)
        self.assertEqual(self.display.view(1).header, self.a)

    def test_title_visible_when_round_ocr_fails(self):
        for title in ("701", "STANDARD CRICKET", "COUNT-UP"):
            self.display.reset()
            partial = parse_header(title)
            self.observe(partial, 0)
            self.assertEqual(self.display.view(0).header, partial)
            for now in (1, 4, 8, 12):
                self.observe(partial, now)
                self.assertEqual(self.display.view(now).header, partial)
                self.assertIn("ラウンドの認識待ち", self.display.view(now).status)
            self.assertIn("ゲーム名確認済み", self.display.view(12).status)

    def test_round_partial_does_not_hide_mode(self):
        self.confirm()
        self.observe(parse_header("701"), 2)
        self.assertEqual(self.display.view(2).header, self.a)
        self.observe(parse_header("701"), 8)
        self.assertEqual(self.display.view(9).header, parse_header("701"))

    def test_new_mode_can_be_detected_without_round(self):
        self.confirm()
        c = parse_header("STANDARD CRICKET")
        self.observe(c, 2)
        self.assertEqual(self.display.view(2).header, self.a)
        self.observe(c, 3)
        self.assertEqual(self.display.view(3).header, c)
        self.assertIsNone(self.display.view(3).header.round)

    def test_round_only_without_mode(self):
        reading = parse_header("2/15 ROUND")
        self.observe(reading, 0)
        self.assertEqual(self.display.view(0).header, reading)
        self.observe(self.a, 1)
        self.assertEqual(self.display.view(1).header, self.a)

    def test_no_frames_vs_unrecognized_ocr(self):
        self.assertIn("新しいOCR結果待ち", self.display.view(0).status)
        self.observe(self.blank, 1)
        self.assertIn("OCR動作中", self.display.view(1).status)
        self.display.interrupted()
        self.assertIn("新しいOCR結果待ち", self.display.view(2).status)

    def test_blank_and_round_transition_does_not_flicker(self):
        self.confirm()
        self.observe(self.blank, 2)
        self.assertEqual(self.display.view(2).header, self.a)
        self.assertIn("再認識待ち", self.display.view(2).status)
        self.observe(self.b, 3)
        self.assertEqual(self.display.view(3).header, self.a)
        self.observe(self.b, 4)
        self.assertEqual(self.display.view(4).header, self.b)
        self.assertIn("確認済み", self.display.view(4).status)

    def test_locked_title_status_and_bust(self):
        self.confirm()
        self.observe(GameHeader("701", 1, 15, "locked_mode"), 2)
        self.assertIn("認識済みの試合名を保持", self.display.view(2).status)
        self.display.observe_banner(BannerEvent("bust"), 100, 3)
        self.assertEqual(self.display.view(3).header, self.a)
        self.assertIn("BUST", self.display.view(3).status)
        self.display.observe_banner(BannerEvent("change"), 100, 4)
        self.assertEqual(self.display.view(4).header.round, 2)

    def test_one_false_mode_does_not_replace_confirmed(self):
        self.confirm()
        self.observe(self.c, 2)
        self.assertEqual(self.display.view(2).header, self.a)
        self.observe(self.c, 3)
        self.assertEqual(self.display.view(3).header, self.c)

    def test_disconnect_and_invalid_readings_do_not_extend_hold(self):
        self.confirm()
        self.display.interrupted()
        self.stability.reset()
        self.assertEqual(self.display.view(4).header, self.a)
        self.observe(self.blank, 8.999)
        self.assertEqual(self.display.view(8.999).header, self.a)
        self.assertIsNone(self.display.view(9).header)
        self.assertNotIn("確認済み", self.display.view(9).status)

    def test_no_messages_also_expires(self):
        self.confirm()
        self.assertIsNone(self.display.view(9).header)

    def test_change_notice_does_not_advance_round(self):
        self.confirm()
        self.display.board_change(2)
        self.assertIn("CHANGE通知（ボード）", self.display.view(2).status)
        self.assertEqual(self.display.view(2).header, self.a)
        self.assertNotIn("CHANGE通知", self.display.view(5).status)
        self.assertEqual(self.display.view(5).header, self.a)

    def test_menu_like_does_not_show_game_or_flicker_once(self):
        self.confirm()
        menu = GameHeader(None, None, None, "menu_like")
        self.observe(menu, 2)
        self.assertEqual(self.display.view(2).header, self.a)
        self.assertIn("メニュー候補", self.display.view(2).status)
        self.observe(menu, 3)
        self.assertIsNone(self.display.view(3).header)
        self.observe(self.b, 4)
        self.assertEqual(self.display.view(4).header, self.b)

    def test_banner_immediate_round_and_stale_header_guard(self):
        previous=parse_header("701\n9/15 ROUND")
        self.observe(previous,0)
        self.observe(previous,1)
        self.display.observe_banner(BannerEvent("round",10),100,2)
        self.assertEqual(self.display.view(2).header,parse_header("701\n10/15 ROUND"))
        self.assertIn("即時反映",self.display.view(2).status)
        self.display.observe_banner(BannerEvent("round",10),100,2.5)
        self.assertEqual(self.display.view(2.5).header.round,10)
        self.observe(previous,3)
        self.observe(previous,4)
        self.assertEqual(self.display.view(4).header.round,10)
        self.observe(parse_header("701\n10/15 ROUND"),5)
        self.assertEqual(self.display.view(5).header.round,10)

    def test_change_over_do_not_increment_in_multiplayer(self):
        self.display.set_solo_prediction(False)
        self.confirm()
        self.display.observe_banner(BannerEvent("change"),100,2)
        self.assertEqual(self.display.view(2).header,self.a)
        self.assertIn("画面: CHANGE",self.display.view(2).status)
        self.display.observe_banner(BannerEvent("round_over"),120,3)
        self.assertEqual(self.display.view(3).header,self.a)
        self.assertIn("ROUND OVER",self.display.view(3).status)

    def test_solo_change_predicts_once_and_matching_header_confirms(self):
        self.confirm()
        change = BannerEvent("change")
        self.display.observe_banner(change,100,2)
        self.assertEqual(self.display.view(2).header,self.b)
        self.assertIn("仮表示",self.display.view(2).status)
        self.assertEqual(self.display.round.value,(1,15))  # actual reading untouched
        for t in (2.5,3,3.5):
            self.display.observe_banner(change,100,t)
            self.assertEqual(self.display.view(t).header,self.b)
        self.display.observe_banner(BannerEvent("round",2),100,4)
        self.assertEqual(self.display.view(4).header,self.b)
        self.assertIsNotNone(self.display.round_preview)
        self.observe(self.b,5)
        self.assertIsNone(self.display.round_preview)
        self.assertEqual(self.display.round.value,(2,15))
        self.assertIn("左上で確認 2/15",self.display.view(5).status)
        # A repeated animation before two regular readings cannot advance again.
        self.display.observe_banner(change,100,5.2)
        self.assertEqual(self.display.view(5.2).header,self.b)
        self.observe(self.b,6)
        self.observe(self.b,7)
        self.display.observe_banner(change,100,8)
        self.assertEqual(self.display.view(8).header.round,3)

    def test_conflicting_left_number_wins_after_two_clean_reads(self):
        self.confirm()
        self.display.observe_banner(BannerEvent("change"),100,2)
        self.assertEqual(self.display.view(2).header.round,2)
        self.observe(self.a,3)
        self.assertEqual(self.display.view(3).header.round,2)
        self.observe(self.a,4)
        self.assertEqual(self.display.view(4).header.round,1)
        self.assertIn("左上優先",self.display.view(4).status)
        self.assertIsNone(self.display.round_preview)
        # The corrected value is the base for the next CHANGE.
        self.display.observe_banner(BannerEvent("change"),100,5)
        self.assertEqual(self.display.view(5).header.round,2)

    def test_matching_after_single_wrong_header(self):
        self.confirm()
        self.display.observe_banner(BannerEvent("change"),100,2)
        self.observe(parse_header("701\n7/15 ROUND"),3)
        self.observe(self.b,4)
        self.assertEqual(self.display.view(4).header,self.b)
        self.assertIsNone(self.display.round_preview)

    def test_change_at_final_round_and_unknown_context(self):
        self.display.observe_banner(BannerEvent("change"),100,0)
        self.assertIsNone(self.display.view(0).header)
        last=parse_header("COUNT-UP\n8/8 ROUND")
        self.observe(last,1)
        self.observe(last,2)
        self.display.observe_banner(BannerEvent("change"),100,3)
        self.assertEqual(self.display.view(3).header,last)
        self.assertIsNone(self.display.round_preview)
        self.display.observe_banner(BannerEvent("round_over"),100,4)
        self.assertEqual(self.display.view(4).header,last)

    def test_preview_clears_on_menu_and_mode_change(self):
        self.confirm()
        self.display.observe_banner(BannerEvent("change"),100,2)
        menu=GameHeader(None,None,None,"menu_like")
        self.observe(menu,3)
        self.observe(menu,4)
        self.assertIsNone(self.display.view(4).header)
        self.observe(self.c,5)
        self.assertEqual(self.display.view(5).header,self.c)
        self.assertIsNone(self.display.round_preview)

    def test_round_strip_can_reconcile_without_title_if_maximum_matches(self):
        self.confirm()
        self.display.observe_banner(BannerEvent("change"),100,2)
        self.observe(parse_header("2/15 ROUND"),3)
        self.assertEqual(self.display.view(3).header,self.b)
        self.assertIsNone(self.display.round_preview)
        self.assertIn("左上で確認",self.display.view(3).status)
        self.observe(self.b,4)
        self.display.observe_banner(BannerEvent("change"),100,5)
        self.observe(parse_header("2/15 ROUND"),6)
        self.observe(parse_header("2/15 ROUND"),7)
        self.assertEqual(self.display.view(7).header,self.b)
        self.assertIn("左上優先",self.display.view(7).status)

    def test_round_only_with_different_max_does_not_replace_preview(self):
        self.confirm()
        self.display.observe_banner(BannerEvent("change"),100,2)
        self.observe(parse_header("2/8 ROUND"),3)
        self.observe(parse_header("2/8 ROUND"),4)
        self.assertEqual(self.display.view(4).header,self.b)
        self.assertIsNotNone(self.display.round_preview)

    def test_preview_disabled_without_changing_actual_round(self):
        self.confirm()
        self.display.observe_banner(BannerEvent("change"),100,2)
        self.assertEqual(self.display.view(2).header,self.b)
        self.display.set_solo_prediction(False)
        self.assertEqual(self.display.view(2).header,self.a)
        self.display.reset()
        self.assertFalse(self.display.solo_prediction)

    def test_preview_expires_and_disconnect_discards_it(self):
        self.confirm()
        self.display.observe_banner(BannerEvent("change"),100,2)
        self.display.interrupted()
        self.assertEqual(self.display.view(3).header,self.a)
        self.observe(self.a,4)
        self.observe(self.a,5)
        self.display.observe_banner(BannerEvent("change"),100,6)
        self.assertEqual(self.display.view(6).header,self.b)
        self.assertIsNone(self.display.view(14).header)

    def test_banner_jump_and_out_of_range(self):
        self.confirm()
        self.display.observe_banner(BannerEvent("round",10),100,2)
        self.assertEqual(self.display.view(2).header.round,1)
        self.display.observe_banner(BannerEvent("round",10),100,2.5)
        self.assertEqual(self.display.view(2.5).header.round,10)
        self.display.observe_banner(BannerEvent("round",16),100,3)
        self.assertEqual(self.display.view(3).header.round,10)
        self.display.observe_banner(BannerEvent("round",1),100,4)
        self.assertEqual(self.display.view(4).header.round,10)

    def test_unknown_game_banner_does_not_invent_max_round(self):
        self.display.observe_banner(BannerEvent("round",10),100,1)
        self.assertIsNone(self.display.view(1).header)
        self.assertIn("ROUND 10",self.display.view(1).status)

    def test_menu_clears_banner_guard_for_next_game(self):
        self.confirm()
        self.display.observe_banner(BannerEvent("round",2),100,2)
        menu=GameHeader(None,None,None,"menu_like")
        self.observe(menu,3)
        self.observe(menu,4)
        self.observe(self.a,5)
        self.assertEqual(self.display.view(5).header,self.a)

    def test_reset_clears_everything(self):
        self.confirm()
        self.display.board_change(2)
        self.display.reset()
        self.assertIsNone(self.display.view(2).header)
        self.assertNotIn("CHANGE通知", self.display.view(2).status)


if __name__ == "__main__":
    unittest.main()
