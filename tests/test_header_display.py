import unittest

from experiments.companion.header_display import HeaderDisplay
from experiments.companion.header_frames import HeaderStability, parse_header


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

    def test_initial_requires_confirmation(self):
        self.observe(self.a, 0)
        self.assertIsNone(self.display.view(0).header)
        self.observe(self.a, 1)
        self.assertEqual(self.display.view(1).header, self.a)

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

    def test_reset_clears_everything(self):
        self.confirm()
        self.display.board_change(2)
        self.display.reset()
        self.assertIsNone(self.display.view(2).header)
        self.assertNotIn("CHANGE通知", self.display.view(2).status)


if __name__ == "__main__":
    unittest.main()
