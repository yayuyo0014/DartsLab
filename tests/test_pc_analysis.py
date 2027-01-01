import socket
import struct
import unittest
import zlib
from unittest.mock import patch

from app.core.events import EventKind, decode_notification
from experiments.companion.analysis_runtime import Metrics
from experiments.companion.header_frames import (
    FRAME, MAGIC, HeaderStability, header_regions, parse_header, parse_regions,
    read_header_frames, recognize_png, split_header_png,
)
from experiments.companion.receive_pixel import Reading


def png(w=4, h=3):
    def chunk(name, data):
        return struct.pack(">I", len(data)) + name + data + struct.pack(">I", zlib.crc32(name + data))
    pixels = (b"\x00" + b"\xff" * w * 3) * h
    return (b"\x89PNG\r\n\x1a\n" + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(pixels)) + chunk(b"IEND", b""))


def frame(seq=1, data=None, cw=4, ch=3):
    data = png(cw, ch) if data is None else data
    return FRAME.pack(seq, 1000, 2000, 66, 1920, 1080, cw, ch, len(data)) + data


class PcAnalysisTest(unittest.TestCase):
    def test_transport_and_heartbeat(self):
        a, b = socket.socketpair()
        with a, b:
            a.sendall(MAGIC + bytes(FRAME.size) + frame())
            seen = []
            f = next(read_header_frames(b, on_heartbeat=lambda: seen.append(True)))
            self.assertEqual((f.sequence, f.display_id, f.width, f.crop_width), (1, 66, 1920, 4))
            self.assertEqual(f.png, png())
            self.assertEqual(seen, [True])

    def test_malformed_png(self):
        a, b = socket.socketpair()
        with a, b:
            a.sendall(MAGIC + frame(data=b"not png"))
            with self.assertRaises(ValueError):
                next(read_header_frames(b))

    def test_wrong_dimensions(self):
        a, b = socket.socketpair()
        with a, b:
            a.sendall(MAGIC + frame(data=png(5, 3)))
            with self.assertRaises(ValueError):
                next(read_header_frames(b))

    def test_duplicate_frame(self):
        a, b = socket.socketpair()
        with a, b:
            a.sendall(MAGIC + frame() + frame())
            reader = read_header_frames(b)
            next(reader)
            with self.assertRaises(ValueError):
                next(reader)

    def test_oversize(self):
        a, b = socket.socketpair()
        with a, b:
            a.sendall(MAGIC + FRAME.pack(1, 1000, 2000, 66, 1920, 1080, 4, 3, 1_000_001))
            with self.assertRaises(ValueError):
                next(read_header_frames(b))

    def test_game_parse(self):
        for text, mode, r, n in [
            ("501\n1/15 ROUND", "501", 1, 15),
            ("STANDARD\nCRICKET\n2/15 ROUND", "STANDARD CRICKET", 2, 15),
            ("COUNT-UP\n8/8 ROUND", "COUNT-UP", 8, 8),
            ("ＥＡＧＬＥ’Ｓ ＥＹＥ\n１／８ ROUND", "EAGLE'S EYE", 1, 8),
            ("501\n16/15 ROUND", "501", None, None),
            ("301\n501\n1/15 ROUND", None, 1, 15),
            ("personal 501", None, None, None),
            ("501", "501", None, None),
        ]:
            self.assertEqual((p := parse_header(text)).mode, mode)
            self.assertEqual((p.round, p.max_round), (r, n))

    def test_header_regions(self):
        self.assertEqual(header_regions(403, 157), ((0, 0, 387, 100), (0, 100, 387, 51)))
        with self.assertRaises(ValueError):
            header_regions(1, 1)

    def test_split_png(self):
        try:
            import PySide6  # noqa: F401
        except ImportError:
            try:
                import PIL  # noqa: F401
            except ImportError:
                self.skipTest("Qt/Pillow not available")
        title, strip = split_header_png(png(403, 157))
        self.assertEqual(struct.unpack(">II", title[16:24]), (387, 100))
        self.assertEqual(struct.unpack(">II", strip[16:24]), (387, 51))

    def test_separate_regions(self):
        for title in ("301", "501", "701", "901", "1101", "1501"):
            self.assertEqual(parse_regions(title, "1/15 ROUND |"), parse_header(title+"\n1/15 ROUND"))
        self.assertEqual(parse_regions("STANDARD\nCRICKET", "2/15 ROUND"), parse_header("STANDARD CRICKET\n2/15 ROUND"))
        self.assertIsNone(parse_regions("a", "701\n1/15 ROUND").mode)
        self.assertIsNone(parse_regions("7O1", "1/15 ROUND").mode)
        self.assertIsNone(parse_regions("701", "16/15 ROUND").round)
        self.assertIsNone(parse_regions("701\n1/15 ROUND", "").round)

    def test_ocr_pipeline(self):
        with patch("experiments.companion.header_frames.split_header_png", return_value=(b"title", b"round")), \
                patch("experiments.companion.header_frames._recognize_region", side_effect=["701", "1/15 ROUND"]) as recognize:
            reading, elapsed = recognize_png(b"png", "engine")
        self.assertEqual(reading, parse_header("701\n1/15 ROUND"))
        self.assertEqual([c.args for c in recognize.call_args_list], [(b"title", "engine", 6), (b"round", "engine", 7)])
        self.assertGreaterEqual(elapsed, 0)

    def test_stability(self):
        s = HeaderStability()
        a, b = parse_header("501\n1/15 ROUND"), parse_header("701\n1/15 ROUND")
        self.assertIsNone(s.accept(a))
        self.assertEqual(s.accept(a), a)
        self.assertIsNone(s.accept(b))
        self.assertEqual(s.accept(b), b)
        s.reset()
        self.assertIsNone(s.accept(b))
        self.assertIsNone(s.accept(parse_header("unknown")))

    def test_metrics(self):
        m = Metrics()
        for i, (code, interval, missing) in enumerate([(0x52, None, 0), (0x51, 2.9, 0),
                                                        (0x14, 10.0, 0), (0x54, None, 1)], 1):
            e = decode_notification(bytes((0xa2, 3, code, 0, 0x48)), source="pixel")
            m.accept(Reading("x", i, e, interval, missing))
        self.assertEqual((m.hits, m.bulls, m.missing), (3, 2, 1))
        self.assertAlmostEqual(m.bull_ratio, 2/3)
        self.assertAlmostEqual(m.average_interval, 2.9)


if __name__ == "__main__":
    unittest.main()
