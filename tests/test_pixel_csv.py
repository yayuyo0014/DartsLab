import unittest
from tempfile import TemporaryDirectory
from pathlib import Path
from experiments.companion.read_pixel import read_rows


class PixelCsvTests(unittest.TestCase):
    def test_hit_interval_and_change_boundary(self):
        with TemporaryDirectory() as folder:
            path = Path(folder) / "sample.csv"
            path.write_text(
                "sequence,utc_epoch_ms,elapsed_realtime_ns,kind,segment,raw_hex\n"
                "1,1800000000000,1000000000,hit,INNER_BULL,a20352004c\n"
                "2,1800000002500,3500000000,hit,T20,a20350004b\n"
                "3,1800000003000,4000000000,change,,a20354004b\n"
                "4,1800000004000,5000000000,hit,INNER_BULL,a20352004c\n", encoding="utf-8")
            rows = list(read_rows(path))
            self.assertEqual([interval for _, interval in rows], [None, 2.5, None, None])
            self.assertEqual([e.kind.value for e, _ in rows], ["hit","hit","change","hit"])


if __name__ == "__main__":
    unittest.main()
