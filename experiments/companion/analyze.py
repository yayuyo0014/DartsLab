"""Offline, board-filtered analysis of Android full H4 BTSnoop and action windows.

No screen capture, app interception, or network calls. Fixed ATT bearer only.
"""
from __future__ import annotations

import argparse
import csv
import json
import re
import struct
from collections import Counter
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import BinaryIO
from zipfile import ZipFile, is_zipfile

from app.core.events import EventKind, decode_notification

# BTSnoop records use microseconds from the format's epoch, not Unix epoch.
EPOCH_DELTA_US = 0x00DCDDB30F2F8000
MAX_LOG_SIZE = 128 * 1024 * 1024
ATT_CID = 0x0004
WRITE_OPS = {0x12, 0x52, 0x16, 0x18, 0xD2}
NOTIFY_OPS = {0x1B, 0x1D}
OP_NAMES = {
    0x01: "ERROR_RSP", 0x02: "MTU_REQ", 0x03: "MTU_RSP",
    0x04: "FIND_INFO_REQ", 0x05: "FIND_INFO_RSP",
    0x08: "READ_BY_TYPE_REQ", 0x09: "READ_BY_TYPE_RSP",
    0x0A: "READ_REQ", 0x0B: "READ_RSP",
    0x10: "READ_BY_GROUP_REQ", 0x11: "READ_BY_GROUP_RSP",
    0x12: "WRITE_REQ", 0x13: "WRITE_RSP",
    0x16: "PREPARE_WRITE_REQ", 0x18: "EXECUTE_WRITE_REQ",
    0x1B: "NOTIFY", 0x1D: "INDICATE", 0x1E: "CONFIRM",
    0x52: "WRITE_CMD", 0xD2: "SIGNED_WRITE_CMD",
}


@dataclass(frozen=True)
class Packet:
    epoch: float
    from_board_side: bool
    data: bytes
    dropped: int
    truncated: bool


@dataclass(frozen=True)
class Att:
    epoch: float
    incoming: bool
    connection: int
    opcode: int
    body: bytes
    # HCI connection handle and ATT attribute handle are distinct.
    attribute: int | None
    value: bytes


def records(file: BinaryIO):
    header = file.read(16)
    if len(header) != 16 or header[:8] != b"btsnoop\0":
        raise ValueError("完全なBTSnoopログではありません（btsnoop_hci.log を指定）")
    version, linktype = struct.unpack(">II", header[8:])
    if version != 1 or linktype != 1002:
        raise ValueError(f"未対応BTSnoop形式: version={version}, datalink={linktype}（H4=1002のみ対応）")
    while True:
        header = file.read(24)
        if not header:
            break
        if len(header) != 24:
            raise ValueError("BTSnoopレコードのヘッダーが途中で切れています")
        original, included, flags, dropped, stamp = struct.unpack(">IIIIQ", header)
        if included > 1_048_576 or included > original:
            raise ValueError("BTSnoopのレコード長が不正です")
        data = file.read(included)
        if len(data) != included:
            raise ValueError("BTSnoopレコードが途中で切れています")
        yield Packet((stamp - EPOCH_DELTA_US) / 1_000_000, bool(flags & 1), data,
                     dropped, original != included)


def load_packets(path: Path):
    packets = []
    if is_zipfile(path):
        with ZipFile(path) as archive:
            logs = [entry for entry in archive.infolist()
                    if re.search(r"(?:^|/)btsnoop_hci\.log(?:\.last|\.\d+)?$", entry.filename)
                    and not entry.is_dir()]
            if not logs:
                raise ValueError("ZIPに完全なbtsnoop_hci.logがありません。Full HCIログを有効化しBluetooth再起動後に取得してください。btsnoozのみでは判定しません。")
            for entry in logs:
                if entry.file_size > MAX_LOG_SIZE:
                    raise ValueError("ログが128MBを超えます。短い試験をやり直してください")
                with archive.open(entry) as file:
                    packets.extend(records(file))
    else:
        if path.stat().st_size > MAX_LOG_SIZE:
            raise ValueError("ログが128MBを超えます")
        with path.open("rb") as file:
            packets.extend(records(file))
    # Stable chronological order across log rotation. Do not de-duplicate
    # notifications just because their bytes are identical.
    packets.sort(key=lambda p: p.epoch)
    return packets


def mac_from_le(raw: bytes) -> str:
    return ":".join(f"{byte:02X}" for byte in reversed(raw))


def parse_att(packets: list[Packet], address: str):
    active: dict[int, float] = {}
    spans: list[tuple[float, float]] = []

    def end_connection(handle, epoch):
        if handle in active:
            spans.append((active.pop(handle), epoch))
    seen_connections = 0
    fragments: dict[tuple[int, bool], tuple[int, int, bytearray]] = {}
    att: list[Att] = []
    non_att = Counter()
    warnings = Counter()
    if any(p.dropped for p in packets):
        warnings["ログがパケット欠落を報告"] += 1
    for p in packets:
        if not p.data:
            continue
        d = p.data
        if p.truncated:
            warnings["切り詰めレコード"] += 1
        if d[0] == 0x04 and p.from_board_side and len(d) >= 3:
            event, n = d[1:3]
            if len(d) < 3 + n:
                continue
            payload = d[3:3+n]
            # LE Connection Complete / Enhanced Connection Complete (v1/v2).
            if event == 0x3E and len(payload) >= 12 and payload[0] in (0x01, 0x0A, 0x29) and payload[1] == 0:
                handle = int.from_bytes(payload[2:4], "little") & 0xFFF
                end_connection(handle, p.epoch)
                for key in [(handle, False), (handle, True)]:
                    fragments.pop(key, None)
                peer = mac_from_le(payload[6:12])
                if peer == address.upper():
                    active[handle] = p.epoch
                    seen_connections += 1
            elif event == 0x05 and len(payload) >= 4 and payload[0] == 0:
                handle = int.from_bytes(payload[1:3], "little") & 0xFFF
                end_connection(handle, p.epoch)
                for key in [(handle, False), (handle, True)]:
                    fragments.pop(key, None)
            continue
        if d[0] != 0x02 or len(d) < 5:
            continue
        hf, length = struct.unpack("<HH", d[1:5])
        handle, pb = hf & 0xFFF, (hf >> 12) & 3
        if handle not in active:
            continue
        key = (handle, p.from_board_side)
        if p.truncated or len(d) != length + 5:
            warnings["対象ACLの欠落"] += 1
            fragments.pop(key, None)
            continue
        data = d[5:]
        if pb in (0, 2, 3):
            if key in fragments:
                warnings["対象ACL未完了"] += 1
            if len(data) < 4:
                warnings["L2CAPヘッダー不足"] += 1
                fragments.pop(key, None)
                continue
            size, cid = struct.unpack("<HH", data[:4])
            fragments[key] = (size, cid, bytearray(data[4:]))
        elif pb == 1:
            if key not in fragments:
                warnings["対象ACL継続片の開始なし"] += 1
                continue
            fragments[key][2].extend(data)
        if key not in fragments:
            continue
        size, cid, buf = fragments[key]
        if len(buf) < size:
            continue
        fragments.pop(key)
        if len(buf) != size:
            warnings["L2CAP長不一致"] += 1
            continue
        if cid != ATT_CID:
            non_att[cid] += 1  # Count only, never output other channel contents.
            continue
        if not buf:
            continue
        opcode, body = buf[0], bytes(buf[1:])
        attr = None
        value = body
        if opcode in WRITE_OPS | NOTIFY_OPS | {0x0A} and opcode != 0x18 and len(body) >= 2:
            attr = int.from_bytes(body[:2], "little")
            value = body[2:]
        att.append(Att(p.epoch, p.from_board_side, handle, opcode, body, attr, value))
    if fragments:
        warnings["末尾の対象ACL未完了"] += len(fragments)
    if packets:
        spans.extend((start, packets[-1].epoch) for start in active.values())
    return seen_connections, att, non_att, warnings, spans


def recognized(event: Att) -> str:
    if not event.incoming or event.opcode not in NOTIFY_OPS:
        return ""
    decoded = decode_notification(event.value, monotonic_ns=0,
                                  received_at=datetime.fromtimestamp(event.epoch, timezone.utc),
                                  source="hci")
    if decoded.kind == EventKind.HIT:
        return decoded.segment.name
    if decoded.kind == EventKind.CHANGE:
        return "CHANGE"
    return ""


def summarize(packets, att, markers, connection_spans):
    report = []
    for mark in markers:
        label, begin, end = mark["label"], float(mark["start_epoch"]), float(mark["end_epoch"])
        if end <= begin:
            raise ValueError("計測区間の終了時刻が開始以前です")
        # Marks may have second-level precision; report coverage explicitly.
        covered = bool(packets and packets[0].epoch <= begin and packets[-1].epoch >= end)
        connected = any(start <= begin and end <= stop for start, stop in connection_spans)
        section = [e for e in att if begin <= e.epoch <= end]
        sent = [e for e in section if not e.incoming]
        writes = [e for e in sent if e.opcode in WRITE_OPS]
        notices = [e for e in section if recognized(e)]
        report.append({"label": label, "start_epoch": begin, "end_epoch": end,
                       "covered_by_log_range": covered, "connected_throughout": connected, "outgoing_att": len(sent),
                       "outgoing_writes": len(writes), "incoming_recognized": len(notices),
                       "incoming_hits": sum(recognized(e) != "CHANGE" for e in notices),
                       "write_signatures": dict(Counter(f"{OP_NAMES.get(e.opcode, hex(e.opcode))}/{e.attribute if e.attribute is not None else '-'}/{e.value.hex()}" for e in writes))})
    return report


def run(args):
    packets = load_packets(args.log)
    if not packets:
        raise ValueError("ログが空です")
    connections, events, others, warnings, spans = parse_att(packets, args.address)
    markers = json.loads(args.markers.read_text(encoding="utf-8"))
    summary = summarize(packets, events, markers, spans)
    output = args.output or args.markers.parent / "hci-board-summary.json"
    output.parent.mkdir(parents=True, exist_ok=True)
    details = output.with_suffix(".csv")
    issues = list(warnings)
    if not connections:
        issues.append("対象ボードの接続開始パケットがない（アドレス/ログ開始を確認）")
    if not any(row["label"] == "hit-control" and row["incoming_hits"] for row in summary):
        issues.append("命中の陽性対照を確認できない")
    if any(not row["covered_by_log_range"] for row in summary):
        issues.append("ログ範囲外の操作区間がある")
    if any(not row["connected_throughout"] for row in summary):
        issues.append("対象ボードの接続が全区間で継続したと確認できない")
    if any(cid >= 0x0040 for cid in others):
        issues.append("動的L2CAPチャネルあり（EATT等は未解析）")
    eligible = not issues
    result = {"matching_connections": connections, "fixed_att_packets": len(events),
              "other_l2cap_counts": {hex(k): v for k, v in others.items()},
              "warnings": issues, "usable_for_fixed_att_comparison": eligible, "windows": summary}
    output.write_text(json.dumps(result, ensure_ascii=False, indent=2), encoding="utf-8")
    with details.open("w", newline="", encoding="utf-8-sig") as file:
        writer = csv.writer(file)
        writer.writerow(["time_utc", "direction", "connection_handle", "opcode", "attribute_handle", "value_hex", "decoded"])
        for e in events:
            if not any(float(m["start_epoch"]) <= e.epoch <= float(m["end_epoch"]) for m in markers):
                continue
            writer.writerow([datetime.fromtimestamp(e.epoch, timezone.utc).isoformat(timespec="microseconds"),
                             "board_to_phone" if e.incoming else "phone_to_board",
                             f"0x{e.connection:03x}", OP_NAMES.get(e.opcode, f"0x{e.opcode:02x}"),
                             "" if e.attribute is None else f"0x{e.attribute:04x}", e.value.hex(), recognized(e)])
    print(f"対象ボード接続 {connections} / 固定ATT {len(events)}")
    print("操作              送信ATT  書込   命中・CHANGE")
    for row in summary:
        print(f"{row['label']:<17} {row['outgoing_att']:>5} {row['outgoing_writes']:>5} {row['incoming_recognized']:>5}")
    for issue in issues:
        print("注意:", issue)
    print("比較可能" if eligible else "判定保留（ログ条件を確認）")
    print("送信ゼロは観測範囲での結果。ゲーム選択がBLEを使う/使わないことの完全な証明ではありません。")
    print(f"保存: {output}\n詳細: {details}")


def main():
    parser = argparse.ArgumentParser(description="Android HCIログから所有ボードのATTのみ比較")
    parser.add_argument("log", type=Path, help="bugreport.zip または btsnoop_hci.log")
    parser.add_argument("--markers", type=Path, required=True)
    parser.add_argument("--address", required=True, help="所有ボードのMAC")
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if not re.fullmatch(r"(?:[0-9a-fA-F]{2}:){5}[0-9a-fA-F]{2}", args.address):
        parser.error("対象のMACを指定してください")
    try:
        run(args)
    except (OSError, ValueError, KeyError, TypeError) as exc:
        parser.exit(1, f"解析できません: {exc}\n")


if __name__ == "__main__":
    main()
