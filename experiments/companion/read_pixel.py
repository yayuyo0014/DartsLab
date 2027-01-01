"""Inspect a Pixel Probe CSV locally; never treat this as a completed game."""
import argparse
import csv
from datetime import datetime, timezone
from pathlib import Path

from app.core.events import EventKind, decode_notification


def read_rows(path):
    previous = None
    with Path(path).open(encoding="utf-8-sig", newline="") as file:
        for row in csv.DictReader(file):
            clock = int(row["elapsed_realtime_ns"])
            wall = datetime.fromtimestamp(int(row["utc_epoch_ms"]) / 1000, timezone.utc)
            event = decode_notification(bytes.fromhex(row["raw_hex"]), source="pixel",
                                        received_at=wall, monotonic_ns=clock)
            interval = None
            if event.kind == EventKind.HIT:
                if previous is not None and clock >= previous:
                    interval = (clock - previous) / 1_000_000_000
                previous = clock
            else:
                previous = None
            yield event, interval


def main():
    parser = argparse.ArgumentParser(description="Pixel ProbeのCSVを表示")
    parser.add_argument("csv", type=Path)
    args = parser.parse_args()
    hits = changes = 0
    for event, between in read_rows(args.csv):
        hits += event.kind == EventKind.HIT
        changes += event.kind == EventKind.CHANGE
        label = event.segment.name if event.segment else event.kind.value
        interval = "—" if between is None else f"{between:.3f}s" + (" (10秒以上)" if between >= 10 else "")
        print(f"{event.received_at.astimezone():%H:%M:%S.%f} {label:14} {interval:15} {event.raw.hex()}")
    print(f"命中 {hits}, CHANGE {changes}。受信時刻の間隔（実投球時刻やラウンド確定ではありません）。")


if __name__ == "__main__":
    main()
