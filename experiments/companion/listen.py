"""Windows BLE coexistence probe. No game logic, no control writes."""
import argparse
import asyncio
import csv
import re
from pathlib import Path
from time import perf_counter_ns
from datetime import datetime, timezone

from app.core.events import EventKind, NOTIFY_UUID, decode_notification


async def listen(address: str | None, duration: float, output: Path):
    from bleak import BleakClient, BleakScanner

    print("先にPixelの公式アプリでボードと接続してください。接続中の試験を開始します。")
    if address is None:
        devices = await BleakScanner.discover(timeout=8)
        boards = [d for d in devices if "DARTSLIVE" in (d.name or "").upper()]
        if not boards:
            raise RuntimeError("ボードが検索に現れません。--address で既知のアドレスを指定して試せます。")
        if len(boards) != 1:
            raise RuntimeError("複数ボードを検出しました。--address で選択してください。")
        target = boards[0]
    else:
        target = address  # Bleak may need to scan on Windows; no forced reconnect.
    output.parent.mkdir(parents=True, exist_ok=True)
    hits = 0
    changes = 0
    disconnected = asyncio.Event()

    with output.open("x", encoding="utf-8-sig", newline="") as file:
        writer = csv.writer(file)
        writer.writerow(["received_utc", "monotonic_ns", "kind", "segment", "raw_hex"])

        def notify(_sender, data):
            nonlocal hits, changes
            tick = perf_counter_ns()
            wall = datetime.now(timezone.utc)
            event = decode_notification(data, received_at=wall, monotonic_ns=tick)
            hits += event.kind == EventKind.HIT
            changes += event.kind == EventKind.CHANGE
            label = event.segment.name if event.segment else event.kind.value
            writer.writerow([wall.isoformat(timespec="milliseconds"), tick, event.kind.value, label, event.raw.hex()])
            file.flush()
            print(f"{wall.astimezone():%H:%M:%S.%f}  {label}  {event.raw.hex()}", flush=True)

        def on_disconnect(_client):
            disconnected.set()

        async with BleakClient(target, disconnected_callback=on_disconnect, timeout=15) as client:
            await client.start_notify(NOTIFY_UUID, notify)
            print(f"通知待ち（最大{duration:g}秒）。公式画面でも得点が更新されるか確認してください。")
            try:
                await asyncio.wait_for(disconnected.wait(), timeout=duration)
                print("BLE切断を検知。")
            except TimeoutError:
                pass
    print(f"命中 {hits} / チェンジ {changes}。保存: {output}")
    print("同時受信成功の判断には、公式画面でも同じ命中が維持されたことを確認してください。")
    return hits


def main():
    parser = argparse.ArgumentParser(description="公式アプリとのPC BLE同時受信テスト")
    parser.add_argument("--address", help="所有ボードの既知のMAC（任意）")
    parser.add_argument("--seconds", type=float, default=60)
    parser.add_argument("--output", type=Path)
    args = parser.parse_args()
    if args.address and not re.fullmatch(r"(?:[0-9A-Fa-f]{2}:){5}[0-9A-Fa-f]{2}", args.address):
        parser.error("MACアドレス形式を確認してください")
    if not 1 <= args.seconds <= 600:
        parser.error("--seconds は1～600")
    path = args.output or Path("data/companion-probe") / f"direct-{datetime.now():%Y%m%d-%H%M%S-%f}.csv"
    try:
        asyncio.run(listen(args.address, args.seconds, path))
    except KeyboardInterrupt:
        print("停止しました。")
    except Exception as exc:
        print(f"試験できませんでした: {exc}")
        print("公式アプリの接続を確認し、必要なら公式側を再接続してください。同時接続不可の断定はできません。")
        raise SystemExit(1)


if __name__ == "__main__":
    main()
