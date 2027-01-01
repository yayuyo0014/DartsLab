import json
import socket
import unittest
import uuid
from experiments.companion.receive_pixel import StreamHistory, read_connection


SESSION = str(uuid.uuid4())


def notification(seq, tick, raw="a20352004c", session=SESSION):
    return {"type": "notification", "session": session, "sequence": seq,
            "utc_epoch_ms": 1800000000000, "elapsed_realtime_ns": tick,
            "raw_hex": raw}


class PixelLiveTests(unittest.TestCase):
    def test_replay_and_same_hit(self):
        h = StreamHistory()
        a = h.accept(notification(1, 1000000000), SESSION)
        b = h.accept(notification(2, 3500000000), SESSION)
        self.assertIsNone(a.interval)
        self.assertEqual(b.interval, 2.5)
        self.assertIsNone(h.accept(notification(2, 3500000000), SESSION))
        self.assertEqual(h.accept(notification(3, 4000000000), SESSION).interval, .5)

    def test_change_gap_and_restart(self):
        h = StreamHistory()
        h.accept(notification(1, 1000000000), SESSION)
        h.accept(notification(2, 2000000000, "a20354004b"), SESSION)
        self.assertIsNone(h.accept(notification(3, 3000000000), SESSION).interval)
        gap = h.accept(notification(6, 5000000000), SESSION)
        self.assertEqual(gap.missing, 2)
        self.assertIsNone(gap.interval)
        new = str(uuid.uuid4())
        self.assertIsNone(h.accept(notification(1, 6000000000, session=new), new).interval)

    def test_socket_protocol(self):
        one, two = socket.socketpair()
        with one, two:
            frames = [{"type":"hello", "session":SESSION,"version":1},
                      {"type":"heartbeat","session":SESSION},
                      notification(1,1000000000),notification(2,2100000000)]
            two.sendall("".join(json.dumps(f)+"\n" for f in frames).encode())
            two.shutdown(socket.SHUT_WR)
            results = list(read_connection(one, StreamHistory()))
            self.assertEqual(len(results),2)
            self.assertEqual(results[1].interval,1.1)

    def test_invalid_frame(self):
        h = StreamHistory()
        with self.assertRaises(ValueError):
            h.accept(notification(-1,1), SESSION)
        with self.assertRaises(ValueError):
            h.accept(notification(1,1,session=str(uuid.uuid4())), SESSION)


if __name__ == "__main__":
    unittest.main()
