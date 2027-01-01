"""USB/ADB live receiver for the Pixel Probe. No PC Bluetooth or screen capture."""
from __future__ import annotations

import argparse
import csv
import json
import os
import shutil
import socket
import subprocess
import time
import uuid
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path

from app.core.events import EventKind, InputEvent, decode_notification

DEVICE_PORT = 8765
LINE_LIMIT = 128 * 1024


@dataclass(frozen=True)
class Reading:
    session: str
    sequence: int
    event: InputEvent
    interval: float | None
    missing: int


class StreamHistory:
    """Keep receiver-side sequence and timing across connection retries."""
    def __init__(self):
        self.last: dict[str, tuple[int, int | None]] = {}

    def accept(self, frame: dict, expected_session: str) -> Reading | None:
        if frame.get("type") != "notification" or frame.get("session") != expected_session:
            raise ValueError("受信メッセージの種類またはセッションが不正です")
        seq = frame["sequence"]
        tick = frame["elapsed_realtime_ns"]
        epoch = frame["utc_epoch_ms"]
        if type(seq) is not int or seq < 1 or type(tick) is not int or tick < 0 or type(epoch) is not int:
            raise ValueError("受信時刻または番号が不正です")
        raw = bytes.fromhex(frame["raw_hex"])
        wall = datetime.fromtimestamp(epoch / 1000, timezone.utc)
        event = decode_notification(raw, source="pixel", received_at=wall, monotonic_ns=tick)
        old_seq, last_hit = self.last.get(expected_session, (0, None))
        if seq <= old_seq:
            return None  # replay after a reconnect, never erase genuine equal hits
        missing = seq - old_seq - 1
        interval = None
        if not missing and event.kind == EventKind.HIT and last_hit is not None and tick >= last_hit:
            interval = (tick - last_hit) / 1_000_000_000
        self.last[expected_session] = (seq, tick if event.kind == EventKind.HIT else None)
        return Reading(expected_session, seq, event, interval, missing)


def read_connection(sock, history: StreamHistory, on_connect=None):
    """Read one session until EOF, preserving history on reconnect."""
    with sock.makefile("rb") as source:
        session = None
        while True:
            line = source.readline(LINE_LIMIT + 1)
            if not line:
                return
            if len(line) > LINE_LIMIT or not line.endswith(b"\n"):
                raise ValueError("メッセージが長すぎるか途中で切断されました")
            frame = json.loads(line)
            if not isinstance(frame, dict):
                raise ValueError("JSONオブジェクトが必要です")
            if session is None:
                if frame.get("type") != "hello" or frame.get("version") != 1:
                    raise ValueError("Pixel Probeの通信バージョンが一致しません")
                session = str(uuid.UUID(frame["session"]))
                if on_connect is not None:
                    on_connect(session)
                else:
                    print(f"Pixel接続: セッション {session[:8]}", flush=True)
                continue
            if frame.get("session") != session:
                raise ValueError("セッションが途中で変化しました")
            if frame.get("type") == "heartbeat":
                continue
            reading = history.accept(frame, session)
            if reading is not None:
                yield reading


def locate_adb(explicit: str | None) -> str:
    if explicit:
        if shutil.which(explicit):
            return explicit
        raise RuntimeError(f"adb.exe が見つかりません: {explicit}")
    available = shutil.which("adb")
    if available:
        return available
    local = os.environ.get("LOCALAPPDATA")
    if local:
        path = Path(local) / "Android" / "Sdk" / "platform-tools" / "adb.exe"
        if path.is_file():
            return str(path)
    raise RuntimeError("adbが見つかりません。--adb で Android SDK の adb.exe を指定してください")


def adb_command(args, *params):
    return [locate_adb(args.adb), *(["-s", args.serial] if args.serial else ["-d"]), *params]


def run(args):
    prefix = adb_command(args)
    result = subprocess.run([*prefix, "forward", "tcp:0", f"tcp:{DEVICE_PORT}"],
                            check=True, capture_output=True, text=True, timeout=30)
    port = int(result.stdout.strip())
    if not 1 <= port <= 65535:
        raise ValueError("ADBがポート番号を返しませんでした")
    path = args.output or Path("data/companion-probe") / f"pixel-live-{datetime.now():%Y%m%d-%H%M%S-%f}.csv"
    history = StreamHistory()
    try:
        path.parent.mkdir(parents=True, exist_ok=True)
        print(f"USB受信準備完了。PCのlocalhost:{port} → Pixel:{DEVICE_PORT}", flush=True)
        print("公式アプリ→Probeの順で受信を開始してください。Ctrl+Cで停止。", flush=True)
        with path.open("x", encoding="utf-8-sig", newline="") as file:
            writer = csv.writer(file)
            writer.writerow(["session", "sequence", "received_utc", "elapsed_realtime_ns",
                             "pc_received_utc", "kind", "segment", "raw_hex", "interval_seconds", "missing_before"])
            file.flush()
            waiting_reported = False
            while True:
                try:
                    with socket.create_connection(("127.0.0.1", port), timeout=4) as sock:
                        sock.settimeout(10)
                        for reading in read_connection(sock, history):
                            event = reading.event
                            label = event.segment.name if event.segment else event.kind.value
                            interval = "—" if reading.interval is None else f"{reading.interval:.3f}s"
                            if reading.interval is not None and reading.interval >= 10:
                                interval += " (10秒以上)"
                            # The PC arrival time is diagnostic only; timing uses the Pixel's monotonic clock.
                            now = datetime.now(timezone.utc)
                            writer.writerow([reading.session, reading.sequence, event.received_at.isoformat(),
                                             event.monotonic_ns, now.isoformat(), event.kind.value, label,
                                             event.raw.hex(), "" if reading.interval is None else reading.interval,
                                             reading.missing])
                            file.flush()
                            if reading.missing:
                                print(f"注意: {reading.missing}件の抜け（スマホCSVに残っている可能性あり）", flush=True)
                            print(f"{event.received_at.astimezone():%H:%M:%S.%f}  #{reading.sequence:<5}  {label:<14}  {interval}  {event.raw.hex()}", flush=True)
                            waiting_reported = False
                except (OSError, ValueError, KeyError, TypeError, OverflowError) as exc:
                    if not waiting_reported:
                        print(f"PC接続待ち・再試行中: {exc}", flush=True)
                        waiting_reported = True
                time.sleep(1)
    except KeyboardInterrupt:
        print(f"\n受信終了。保存: {path}", flush=True)
    finally:
        # Remove only the ephemeral forward that this process created.
        try:
            subprocess.run([*prefix, "forward", "--remove", f"tcp:{port}"],
                           capture_output=True, timeout=10)
        except (OSError, subprocess.TimeoutExpired):
            pass


def main():
    parser = argparse.ArgumentParser(description="USB経由でPixel Probeの命中通知をリアルタイム受信")
    parser.add_argument("--adb", help="adb.exe のパス（自動検出できない場合）")
    parser.add_argument("--serial", help="対象のadb端末ID（省略時はUSB端末）")
    parser.add_argument("--output", type=Path, help="PC側の保存先CSV。既存ファイルは上書きしない")
    args = parser.parse_args()
    try:
        run(args)
    except (OSError, ValueError, RuntimeError, subprocess.SubprocessError) as exc:
        parser.exit(1, f"受信を開始できません: {exc}\nPixelのUSBデバッグ・adb認識を確認してください。\n")


if __name__ == "__main__":
    main()
