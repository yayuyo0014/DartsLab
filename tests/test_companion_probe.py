import io
import asyncio
import csv
import sys
from types import SimpleNamespace
from unittest.mock import patch
import struct
import unittest
from pathlib import Path
from tempfile import TemporaryDirectory
from zipfile import ZipFile

from experiments.companion.listen import listen
from experiments.companion.capture import phone_clock
from experiments.companion.analyze import (
    EPOCH_DELTA_US, Packet, load_packets, parse_att, recognized, records, summarize,
)

ADDRESS = "12:34:56:78:9A:BC"  # entirely synthetic
BASE = 1_800_000_000.0


def packet(t, incoming, data, truncated=False, dropped=0):
    return Packet(BASE + t, incoming, data, dropped, truncated)


def connection(handle, address=ADDRESS, t=0, opcode=1):
    payload = bytes([opcode, 0]) + struct.pack("<H", handle) + b"\0\0" + bytes.fromhex(address.replace(":", ""))[::-1] + bytes(7)
    return packet(t, True, bytes([4, 0x3E, len(payload)]) + payload)


def disconnect(handle, t):
    return packet(t, True, b"\x04\x05\x04\x00" + struct.pack("<H", handle) + b"\x13")


def acl(handle, payload, t, incoming, pb=2):
    return packet(t, incoming, b"\x02" + struct.pack("<HH", handle | (pb << 12), len(payload)) + payload)


def l2cap(att, cid=4):
    return struct.pack("<HH", len(att), cid) + att


def fixture(packets):
    result = b"btsnoop\0" + struct.pack(">II", 1, 1002)
    for p in packets:
        data = p.data
        result += struct.pack(">IIIIQ", len(data) + int(p.truncated), len(data), int(p.from_board_side), p.dropped,
                              round(p.epoch*1_000_000) + EPOCH_DELTA_US) + data
    return result


class HciTests(unittest.TestCase):
    def test_header_timestamp_and_zip_rotation(self):
        a, b = connection(1), disconnect(1, 6)
        self.assertEqual(list(records(io.BytesIO(fixture([a,b])))), [a,b])
        with TemporaryDirectory() as folder:
            path = Path(folder)/"bugreport.zip"
            with ZipFile(path, "w") as z:
                z.writestr("FS/data/misc/bluetooth/logs/btsnoop_hci.log", fixture([b]))
                z.writestr("FS/data/misc/bluetooth/logs/btsnoop_hci.log.last", fixture([a]))
                z.writestr("unrelated-private.txt", "ignored")
            self.assertEqual(load_packets(path), [a,b])

    def test_board_filter_handle_reuse_and_notifications(self):
        raw = b"\x1b\x25\x00\xa2\x03\x52\x00\x4c"
        events = [connection(1), connection(2,"00:00:00:00:00:02"),
                  acl(2,l2cap(raw),1,True), acl(1,l2cap(raw),2,True),
                  acl(1,l2cap(raw),3,True), disconnect(1,4),
                  connection(1,"00:00:00:00:00:03",5), acl(1,l2cap(raw),6,True)]
        count, att, _, warnings, spans = parse_att(events, ADDRESS)
        self.assertEqual(count,1)
        self.assertEqual([recognized(e) for e in att], ["INNER BULL","INNER BULL"])
        self.assertEqual(spans, [(BASE,BASE+4)])
        self.assertFalse(warnings)

    def test_fragmented_att_and_write_direction(self):
        write = b"\x12\x25\x00\x01\x00"
        payload = l2cap(write)
        packets = [connection(4), acl(4,payload[:6],1,False), acl(4,payload[6:],1.1,False,1), disconnect(4,3)]
        count, att, _, warnings, spans = parse_att(packets, ADDRESS)
        self.assertEqual(count,1)
        self.assertEqual(len(att),1)
        self.assertEqual((att[0].incoming,att[0].attribute,att[0].value), (False,0x25,b"\x01\x00"))
        self.assertFalse(warnings)

    def test_summary_and_disconnected_window(self):
        packets = [connection(1), acl(1,l2cap(b"\x52\x25\0\x01"),2,False),
                   acl(1,l2cap(b"\x1b\x25\0\xa2\x03\x52\0\x4c"),4,True), disconnect(1,5),
                   connection(1,t=8), disconnect(1,10)]
        _, att, _, _, spans = parse_att(packets, ADDRESS)
        marks=[{"label":"501","start_epoch":BASE+1,"end_epoch":BASE+3},
               {"label":"hit-control","start_epoch":BASE+3.5,"end_epoch":BASE+4.5},
               {"label":"gap","start_epoch":BASE+6,"end_epoch":BASE+7}]
        r=summarize(packets,att,marks,spans)
        self.assertEqual(r[0]["outgoing_writes"],1)
        self.assertEqual(r[1]["incoming_hits"],1)
        self.assertTrue(r[0]["connected_throughout"])
        self.assertFalse(r[2]["connected_throughout"])

    def test_dropped_and_non_att(self):
        packets=[connection(1),acl(1,l2cap(b"\x01\x02",0x40),1,False),
                 packet(2,True,b"",dropped=1)]
        _, att, other, warnings, _ = parse_att(packets,ADDRESS)
        self.assertFalse(att)
        self.assertEqual(other[0x40],1)
        self.assertTrue(warnings)

    def test_truncated_and_invalid_header(self):
        with self.assertRaises(ValueError):
            list(records(io.BytesIO(b"invalid")))
        with self.assertRaises(ValueError):
            list(records(io.BytesIO(fixture([connection(1)])[:-1])))
        packets=[connection(1), packet(1,True,b"\x02\x01\x20\x08\0\x02",truncated=True)]
        _,att,_,warnings,_=parse_att(packets,ADDRESS)
        self.assertFalse(att)
        self.assertTrue(warnings)

    def test_enhanced_connection(self):
        _, att, _, _, _ = parse_att([connection(1,opcode=0x0A),
               acl(1,l2cap(b"\x1b\x25\x00\xa2\x03\x54\x00\x4b"),1,True)],ADDRESS)
        self.assertEqual(recognized(att[0]),"CHANGE")


class ListenTests(unittest.IsolatedAsyncioTestCase):
    async def test_direct_listener_keeps_duplicate_notifications(self):
        class FakeClient:
            def __init__(self, target, disconnected_callback, timeout):
                self.callback = disconnected_callback

            async def __aenter__(self):
                return self

            async def __aexit__(self, *args):
                return False

            async def start_notify(self, uuid, notify):
                notify(None, bytes.fromhex("a20352004c"))
                notify(None, bytes.fromhex("a20352004c"))
                notify(None, bytes.fromhex("a20354004b"))
                self.callback(self)

        with TemporaryDirectory() as folder, patch.dict(sys.modules, {
            "bleak": SimpleNamespace(BleakClient=FakeClient, BleakScanner=object)
        }):
            path = Path(folder) / "direct.csv"
            count = await listen(ADDRESS, 1, path)
            self.assertEqual(count, 2)
            with path.open(encoding="utf-8-sig") as file:
                self.assertEqual([r["kind"] for r in csv.DictReader(file)], ["hit","hit","change"])

    async def test_phone_clock_falls_back(self):
        with patch("experiments.companion.capture.subprocess.run",
                   side_effect=[SimpleNamespace(stdout="1800000000.%N"),
                                SimpleNamespace(stdout="1800000000")]):
            self.assertEqual(phone_clock(["adb"]), BASE)


if __name__ == "__main__":
    unittest.main()
