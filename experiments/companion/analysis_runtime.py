"""Independent USB receivers, latest-frame OCR worker, diagnostic CSV output."""
from __future__ import annotations

import csv
import queue
import socket
import subprocess
import threading
import time
from contextlib import contextmanager, ExitStack
from datetime import datetime, timezone
from pathlib import Path

from app.core.events import EventKind
from experiments.companion.header_frames import (
    DEVICE_CROP_PORT, HeaderStability, check_tesseract, locate_tesseract, no_console, read_header_frames, recognize_frame,
)
from experiments.companion.game_lifecycle import FrameStamp, GameEvent, GameLifecycle
from experiments.companion.receive_pixel import DEVICE_PORT, StreamHistory, locate_adb, read_connection


class Metrics:
    def __init__(self):
        self.hits = self.bulls = self.interval_count = self.missing = 0
        self.interval_sum = 0.0

    def accept(self, reading):
        self.missing += reading.missing
        if reading.event.kind != EventKind.HIT or reading.event.segment is None:
            return
        self.hits += 1
        if reading.event.segment.code in (0x51, 0x52):
            self.bulls += 1
        if reading.interval is not None and 0 <= reading.interval < 10:
            self.interval_count += 1
            self.interval_sum += reading.interval

    @property
    def bull_ratio(self):
        return self.bulls / self.hits if self.hits else None

    @property
    def average_interval(self):
        return self.interval_sum / self.interval_count if self.interval_count else None


@contextmanager
def adb_forward(prefix, device_port):
    result = subprocess.run([*prefix, "forward", "tcp:0", f"tcp:{device_port}"],
                            check=True, capture_output=True, text=True, timeout=8, **no_console())
    port = int(result.stdout.strip())
    if not 1 <= port <= 65535:
        raise ValueError("ADBポートが不正です")
    try:
        yield port
    finally:
        try:
            subprocess.run([*prefix, "forward", "--remove", f"tcp:{port}"],
                           capture_output=True, timeout=5, **no_console())
        except (OSError, subprocess.SubprocessError):
            pass


class AnalysisRuntime:
    """BLE, images, OCR are independent workers; GUI consumes small result messages."""
    def __init__(self, emit, *, adb=None, serial=None, engine=None,
                 data_dir=Path("data/companion-probe")):
        self.emit = emit
        self.adb = adb
        self.serial = serial
        self.engine = engine
        self.data_dir = data_dir
        self.stop_event = threading.Event()
        self.image_stop = threading.Event()
        self.ocr_ready = threading.Event()
        self.frames = queue.Queue(maxsize=1)
        self.threads = []
        self.sockets = set()
        self.socket_lock = threading.Lock()
        self.history = StreamHistory()
        self.generation = 0
        self.generation_lock = threading.Lock()
        self.stability = HeaderStability()
        self.paths = {}

    def start(self):
        exe = locate_adb(self.adb)
        self.prefix = [exe, *(["-s", self.serial] if self.serial else ["-d"])]
        self.data_dir.mkdir(parents=True, exist_ok=True)
        suffix = datetime.now().strftime("%Y%m%d-%H%M%S-%f")
        self.paths = {name: self.data_dir / f"analysis-{name}-{suffix}.csv"
                      for name in ("throws", "header", "games")}
        # OCR may not be installed; BLE input remains usable.
        try:
            self.engine = locate_tesseract(self.engine)
            self.emit("engine", f"Tesseract: {self.engine}")
        except RuntimeError as exc:
            self.engine = None
            self.emit("engine", str(exc))
        for fn, name in ((self._ble, "BLE"), (self._images, "images"), (self._ocr, "OCR")):
            thread = threading.Thread(target=fn, name=f"DartsLab-{name}", daemon=True)
            self.threads.append(thread)
            thread.start()

    def stop(self):
        self.stop_event.set()
        with self.socket_lock:
            sockets = list(self.sockets)
        for sock in sockets:
            try:
                sock.shutdown(socket.SHUT_RDWR)
            except OSError:
                pass
            try:
                sock.close()
            except OSError:
                pass
        self._drop_frame()

    def _drop_frame(self):
        try:
            self.frames.get_nowait()
        except queue.Empty:
            pass

    def _next_generation(self):
        with self.generation_lock:
            self.generation += 1
            self._drop_frame()
            return self.generation

    @contextmanager
    def _connection(self, port):
        with adb_forward(self.prefix, port) as host_port:
            if self.stop_event.is_set():
                raise OSError("停止")
            with socket.create_connection(("127.0.0.1", host_port), timeout=3) as sock:
                sock.settimeout(6)
                with self.socket_lock:
                    self.sockets.add(sock)
                try:
                    yield sock
                finally:
                    with self.socket_lock:
                        self.sockets.discard(sock)

    def _status(self, kind, message):
        if not self.stop_event.is_set():
            self.emit(kind, message)

    def _ble(self):
        try:
            with self.paths["throws"].open("x", encoding="utf-8-sig", newline="") as f:
                writer = csv.writer(f)
                writer.writerow(["session", "sequence", "received_utc", "elapsed_realtime_ns",
                                 "kind", "segment", "raw_hex", "interval_seconds", "missing_before"])
                f.flush()
                while not self.stop_event.is_set():
                    try:
                        with self._connection(DEVICE_PORT) as sock:
                            for reading in read_connection(sock, self.history,
                                    on_connect=lambda _: self._status("ble", "投球USB: 接続済み・命中通知待ち")):
                                if self.stop_event.is_set():
                                    break
                                e = reading.event
                                try:
                                    writer.writerow([reading.session, reading.sequence, e.received_at.isoformat(),
                                                     e.monotonic_ns, e.kind.value,
                                                     e.segment.name if e.segment else "",
                                                     e.raw.hex(), reading.interval if reading.interval is not None else "",
                                                     reading.missing])
                                    f.flush()
                                except (OSError, csv.Error) as exc:
                                    self._status("ble", f"投球保存失敗: {exc}")
                                    return
                                self.emit("throw", reading)
                                self._status("ble", "投球USB: 受信中・最新通知 "
                                             + e.received_at.astimezone().strftime("%H:%M:%S"))
                        self._status("ble", "投球USB: 切断・再接続待ち（Pixelの通知受信を確認）")
                    except (OSError, ValueError, KeyError, TypeError, EOFError, OverflowError,
                            subprocess.SubprocessError) as exc:
                        self._status("ble", f"投球通知の受信待ち: {type(exc).__name__}（Pixelの通知だけ受信するを確認）")
                    self.stop_event.wait(1.5)
        except OSError as exc:
            self._status("ble", f"投球保存失敗: {exc}")

    def _images(self):
        # Without OCR there is no reason to request/receive images.
        if not self.engine:
            self._status("image", "OCRエンジン未設定・画像取得なし")
            return
        while not self.stop_event.is_set() and not self.image_stop.is_set():
            if self.ocr_ready.wait(0.25):
                break
        while not self.stop_event.is_set() and not self.image_stop.is_set():
            gen = self._next_generation()
            latest = time.monotonic()
            cleared = False

            def heartbeat():
                nonlocal gen, cleared
                if self.stop_event.is_set() or self.image_stop.is_set():
                    raise EOFError("画像受信停止")
                if not cleared and time.monotonic() - latest >= 3.5:
                    gen = self._next_generation()
                    cleared = True
                    self._status("header_clear", None)
                    self._status("image", "公式ゲーム画面の新しい画像を待っています")
            try:
                with self._connection(DEVICE_CROP_PORT) as sock:
                    self._status("image", "画像転送に接続・最初の画像待ち")
                    for frame in read_header_frames(sock, on_heartbeat=heartbeat):
                        if self.stop_event.is_set() or self.image_stop.is_set():
                            break
                        latest = time.monotonic()
                        cleared = False
                        self._status("image", f"画像受信 {frame.crop_width}×{frame.crop_height} / #{frame.sequence}"
                                     + (" + 演出帯" if frame.banner_png is not None else ""))
                        self._drop_frame()
                        try:
                            self.frames.put_nowait((gen, frame))
                        except queue.Full:
                            pass
                        del frame
            except (OSError, EOFError, ValueError, subprocess.SubprocessError) as exc:
                self._status("image", f"画像転送待ち: {type(exc).__name__}")
            finally:
                self._next_generation()
                self._status("header_clear", None)
            self.stop_event.wait(1.5)

    def _ocr(self):
        if not self.engine:
            self._status("game_status", "試合記録: OCRエンジン未設定")
            return
        last_generation = None
        consecutive_errors = 0
        try:
            check_tesseract(self.engine)
        except (OSError, RuntimeError, subprocess.SubprocessError) as exc:
            self._status("ocr", f"OCRエンジン準備失敗: {exc}")
            self._status("game_status", "試合記録: OCR準備失敗")
            self.image_stop.set()
            return
        tracker = GameLifecycle()
        try:
            with self.paths["header"].open("x", encoding="utf-8-sig", newline="") as f, ExitStack() as files:
                writer = csv.writer(f)
                writer.writerow(["received_utc", "pixel_epoch_ms", "frame_sequence", "mode_candidate",
                                 "round", "max_round", "confirmed_twice", "ocr_ms", "layout_hint",
                                 "banner_kind", "banner_round", "pixel_elapsed_ns", "display_id",
                                 "generation"])
                f.flush()
                game_writer = None
                try:
                    game_file = files.enter_context(self.paths["games"].open("x", encoding="utf-8-sig", newline=""))
                    game_writer = csv.writer(game_file)
                    game_writer.writerow(["detected_utc", *GameEvent.CSV_COLUMNS])
                    game_file.flush()
                except (OSError, csv.Error) as exc:
                    game_writer = None
                    self._status("game_status", f"試合記録の保存失敗: {exc}（投球・OCR記録は継続）")

                def publish(events):
                    nonlocal game_writer
                    if game_writer is None:
                        return
                    try:
                        for event in events:
                            game_writer.writerow([datetime.now(timezone.utc).isoformat(), *event.csv_row()])
                        if events:
                            game_file.flush()
                    except (OSError, csv.Error) as exc:
                        game_writer = None
                        self._status("game_status", f"試合記録の保存失敗: {exc}（投球・OCR記録は継続）")
                        return
                    self._status("game_status", tracker.status_text)

                self.ocr_ready.set()
                publish([])
                try:
                    while not self.stop_event.is_set():
                        with self.generation_lock:
                            if last_generation is not None and self.generation != last_generation:
                                publish(tracker.gap("capture_gap"))
                                self.stability.reset()
                                last_generation = self.generation
                        try:
                            generation, frame = self.frames.get(timeout=0.5)
                        except queue.Empty:
                            continue
                        if generation != last_generation:
                            if last_generation is not None:
                                publish(tracker.gap("capture_gap"))
                            self.stability.reset()
                            last_generation = generation
                        stamp = FrameStamp(frame.epoch_ms, frame.elapsed_ns, frame.sequence,
                                           frame.display_id, generation)
                        try:
                            reading, banner, elapsed = recognize_frame(frame, self.engine)
                        except (OSError, ValueError, ImportError, RuntimeError, subprocess.SubprocessError) as exc:
                            consecutive_errors += 1
                            self.stability.reset()
                            publish(tracker.gap("ocr_error"))
                            self._status("ocr", f"OCRエラー: {exc}")
                            self._status("header_clear", None)
                            if consecutive_errors >= 3:
                                self.image_stop.set()
                                self._status("ocr", "OCRが連続3回失敗したため画像受信を停止。設定確認後に再起動してください。")
                                return
                            continue
                        finally:
                            del frame
                        consecutive_errors = 0
                        with self.generation_lock:
                            if generation != self.generation or self.stop_event.is_set():
                                self.stability.reset()
                                continue
                            confirmed = self.stability.accept(reading)
                            writer.writerow([datetime.now(timezone.utc).isoformat(), stamp.epoch_ms,
                                             stamp.sequence, reading.mode or "", reading.round or "",
                                             reading.max_round or "", bool(confirmed), elapsed, reading.layout_hint,
                                             banner.kind if banner else "", banner.round if banner and banner.round else "",
                                             stamp.elapsed_ns, stamp.display_id, stamp.generation])
                            f.flush()
                            events = tracker.observe(reading, banner, stamp)
                            if banner is not None:
                                self.emit("banner", (banner, elapsed))
                            else:
                                # Raw values above stay unmodified for debugging;
                                # only the on-screen view uses the locked context.
                                display_reading = tracker.presentation_header(reading)
                                display_confirmed = confirmed if display_reading == reading else None
                                self.emit("header", (display_reading, display_confirmed, elapsed))
                            publish(events)
                finally:
                    # Even when stopping or raw OCR writes fail, keep the
                    # last observed game as interrupted instead of completed.
                    publish(tracker.stop())
        except (OSError, csv.Error) as exc:
            self._status("ocr", f"OCR結果保存失敗: {exc}")
            self.image_stop.set()
            self._status("game_status", "試合記録: OCR停止")
