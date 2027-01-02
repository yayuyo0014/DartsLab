"""Start and stop only DartsLab's analysis of an already running game.

The official app and its scrcpy window are entirely user-owned. This module
never launches, restarts, monitors or terminates either of them.
"""
from __future__ import annotations

import subprocess
import threading
import time

from experiments.companion.header_frames import no_console
from experiments.companion.receive_pixel import locate_adb

PROBE_COMPONENT = "jp.dartslab.probe/.PcLaunchActivity"
PC_START = "jp.dartslab.probe.PC_START"  # legacy; never send (v0.9 auto-starts BLE)
PC_PREPARE = "jp.dartslab.probe.PC_PREPARE"
PC_RECEIVE = "jp.dartslab.probe.PC_RECEIVE"
PC_STOP = "jp.dartslab.probe.PC_STOP"


def _run(command, timeout=8, stdout_only=False):
    result = subprocess.run(command, capture_output=True, text=True, errors="replace",
                            timeout=timeout, **no_console())
    output = (result.stdout + "\n" + result.stderr).strip()
    if result.returncode or any(line.lstrip().startswith(("Error:", "Error type ", "Exception", "Security exception", "Permission Denial"))
                               for line in output.splitlines()):
        raise RuntimeError(output[-1200:] or "ADBコマンドに失敗しました")
    return result.stdout.strip() if stdout_only else output


def usb_serial(adb: str):
    serial = _run([adb, "-d", "get-serialno"], stdout_only=True).strip()
    if not serial or serial.lower() in ("unknown", "offline") or any(ch.isspace() for ch in serial):
        raise RuntimeError("USB接続済みのPixelを1台だけ認識できる状態にしてください")
    return serial


def companion_command(adb: str, serial: str, action: str):
    if action not in (PC_PREPARE, PC_RECEIVE, PC_STOP):
        raise ValueError("不正なPC連携操作")
    return [adb, "-s", serial, "shell", "am", "start", "-W", "--display", "0",
            "-a", action, "-n", PROBE_COMPONENT]



class PlayLauncher:
    """Explicit Play starts only the analysis; the game must be connected first."""

    def __init__(self, emit, *, adb=None):
        self.adb = adb
        self.emit = emit
        self.stop_event = threading.Event()
        self.pc_ready = threading.Event()
        self.receive_ready = threading.Event()
        self.receive_requested = threading.Event()
        self.thread = threading.Thread(target=self._run, name="DartsLab-PlayLauncher", daemon=True)

    def start(self):
        self.thread.start()

    def stop(self):
        self.stop_event.set()
        self.receive_ready.clear()
        self.receive_requested.clear()

    def request_receive(self):
        # Further attempts require an explicit retry click.
        if self.stop_event.is_set() or not self.receive_ready.is_set():
            return False
        self.receive_ready.clear()
        self.receive_requested.set()
        return True

    @property
    def alive(self):
        return self.thread.is_alive()

    def _status(self, text):
        self.emit("status", text)

    def _run(self):
        attempted = False
        prepared = False
        adb = serial = None
        cleanup_failed = False
        try:
            self._status("受信: USB接続を確認中")
            adb = locate_adb(self.adb)
            serial = usb_serial(adb)
            if self.stop_event.is_set():
                return
            self.emit("ready", (adb, serial))
            # Wait for the GUI to start the PC receivers before opening the
            # Android companion. No Android action on a failed PC startup.
            deadline = time.monotonic() + 15
            while not self.pc_ready.is_set():
                if self.stop_event.wait(0.05):
                    return
                if time.monotonic() >= deadline:
                    raise RuntimeError("PC受信の準備が完了しませんでした")
            if self.stop_event.is_set():
                return
            # Pressing Play is the first explicit receive request, after the
            # user has connected the official app. Android v0.10 checks the
            # registered board's existing GATT connection and never waits
            # for a later connection or starts BLE automatically on retry.
            self.receive_requested.set()
            while not self.stop_event.is_set():
                if not self.receive_requested.wait(0.2):
                    continue
                self.receive_requested.clear()
                if self.stop_event.is_set():
                    break
                try:
                    attempted = True
                    if not prepared:
                        _run(companion_command(adb, serial, PC_PREPARE), timeout=15)
                        prepared = True
                    if self.stop_event.is_set():
                        break
                    _run(companion_command(adb, serial, PC_RECEIVE), timeout=15)
                    self._status("受信開始を要求しました。投球USB・画像転送の状態を確認してください")
                except (OSError, RuntimeError, subprocess.SubprocessError):
                    self._status("受信開始要求に失敗。PixelのProbe v0.10とUSB接続を確認し、再試行してください")
                finally:
                    if not self.stop_event.is_set():
                        self.receive_ready.set()
                        self.emit("receive_available", None)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            self._status(f"受信準備失敗: {exc}")
        finally:
            self.receive_ready.clear()
            self.receive_requested.clear()
            # A timed-out start may have been delivered. Stop only services
            # that the companion itself owns, not manually started services.
            if attempted:
                try:
                    _run(companion_command(adb, serial, PC_STOP), timeout=8)
                except (OSError, RuntimeError, subprocess.SubprocessError):
                    cleanup_failed = True
                    self._status("Pixelへの停止通知に失敗。スマホ側でPC連携・画像転送・投球通知を停止してください")
            if self.stop_event.is_set() and not cleanup_failed:
                self._status("受信: 停止済み（公式アプリは操作していません）")
            self.emit("done", None)
