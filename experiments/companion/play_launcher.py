"""Explicit one-click launch of scrcpy and the owned Android companion.

No shell scripts, no ADB permission changes, and no process-wide kill commands.
The caller may still use the original receiver-only workflow.
"""
from __future__ import annotations

import os
import shlex
import shutil
import subprocess
import threading
from datetime import datetime
from pathlib import Path

from experiments.companion.header_frames import no_console
from experiments.companion.receive_pixel import locate_adb

OFFICIAL_APP = "com.dartslive.dlhome"
PROBE_COMPONENT = "jp.dartslab.probe/.PcLaunchActivity"
PC_START = "jp.dartslab.probe.PC_START"  # legacy; never send (v0.9 auto-starts BLE)
PC_PREPARE = "jp.dartslab.probe.PC_PREPARE"
PC_RECEIVE = "jp.dartslab.probe.PC_RECEIVE"
PC_STOP = "jp.dartslab.probe.PC_STOP"
DEFAULT_OPTIONS = "-f --max-fps=60 -b 25M --audio-codec=raw --audio-buffer=30 --audio-output-buffer=10 --window-x=2000 --new-display=1920x1080"
_FIXED = {"-s", "--serial", "-d", "--select-usb", "-e", "--select-tcpip",
          "--start-app", "--tcpip", "--otg", "--no-video", "--no-control"}


def parse_options(value: str) -> list[str]:
    """The target is fixed to the same USB device; never execute shell text."""
    options = shlex.split(value, posix=True)
    for option in options:
        if (option.split("=", 1)[0] in _FIXED
                or (option.startswith("-s") and not option.startswith("--"))
                or any(option.startswith(flag) and not option.startswith("--")
                       for flag in ("-d", "-e"))):
            raise ValueError("接続先と公式アプリの指定はDartsLabが管理します。scrcpy設定から削除してください。")
    # A virtual display keeps the official game separate from the Probe UI.
    if not any(o == "--new-display" or o.startswith("--new-display=") for o in options):
        options.append("--new-display=1920x1080")
    return options


def find_scrcpy(explicit: str | None = None) -> str | None:
    if explicit:
        path = Path(explicit).expanduser()
        return str(path.resolve()) if path.is_file() else None
    found = shutil.which("scrcpy")
    if found:
        return str(Path(found).resolve())
    downloads = Path.home() / "Downloads"
    candidates = [downloads / "scrcpy.exe", *downloads.glob("scrcpy-win64-*/scrcpy.exe")]
    return next((str(p.resolve()) for p in sorted(candidates, reverse=True) if p.is_file()), None)


def build_scrcpy_command(exe: str, serial: str, options: str):
    return [exe, "--serial", serial, *parse_options(options), f"--start-app={OFFICIAL_APP}"]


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
    """Worker lifetime owns only its scrcpy process and its companion request."""

    def __init__(self, scrcpy: str, options: str, emit, *, restart_official=False,
                 data_dir=Path("data/companion-probe")):
        self.scrcpy = scrcpy
        self.options = options
        self.emit = emit
        self.restart_official = restart_official
        self.data_dir = Path(data_dir)
        self.stop_event = threading.Event()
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
        # Called only from the explicit PC button. One click sends at most
        # one request; a failed connection is never retried automatically.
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
        process = None
        attempted = False
        adb = serial = None
        log_path = None
        cleanup_failed = False
        try:
            self._status("一括起動: USB接続を確認中")
            exe = find_scrcpy(self.scrcpy)
            if exe is None:
                raise RuntimeError("scrcpyの実行ファイルが見つかりません")
            parse_options(self.options)
            bundled = Path(exe).parent / ("adb.exe" if os.name == "nt" else "adb")
            adb = locate_adb(str(bundled) if bundled.is_file() else None)
            serial = usb_serial(adb)
            # No target actions after a stop request. Force-stop is a
            # separately opted-in compatibility setting, never the default.
            if self.stop_event.is_set():
                return
            if self.restart_official:
                _run([adb, "-s", serial, "shell", "am", "force-stop", OFFICIAL_APP])
            if self.stop_event.is_set():
                return
            self.data_dir.mkdir(parents=True, exist_ok=True)
            log_path = self.data_dir / f"scrcpy-{datetime.now():%Y%m%d-%H%M%S-%f}.log"
            env = dict(os.environ)
            env["ADB"] = adb
            self._status("一括起動: scrcpyで公式アプリを起動中")
            with log_path.open("xb") as log:
                process = subprocess.Popen(build_scrcpy_command(exe, serial, self.options),
                                           cwd=str(Path(exe).parent), env=env, stdout=log,
                                           stderr=subprocess.STDOUT, **no_console())
            if self.stop_event.wait(0.8):
                return
            if process.poll() is not None:
                raise RuntimeError(f"scrcpyが終了しました (code {process.returncode})")
            self.emit("ready", (adb, serial))
            if self.stop_event.is_set():
                return
            try:
                attempted = True
                # A distinct action prevents even an older v0.9 APK
                # from interpreting preparation as an automatic BLE start.
                _run(companion_command(adb, serial, PC_PREPARE), timeout=15)
                self._status("公式アプリがボードに接続してから「投球通知を受信開始」を押してください")
            except (OSError, RuntimeError, subprocess.SubprocessError):
                self._status("Pixelの準備に失敗。Probe v0.10を確認し、必要ならスマホで手動受信してください")
            if not self.stop_event.is_set():
                self.receive_ready.set()
                self.emit("receive_available", None)
            while not self.stop_event.wait(0.35):
                if process.poll() is not None:
                    self._status(f"scrcpyが終了しました（code {process.returncode}）")
                    break
                if self.receive_requested.is_set() and not self.stop_event.is_set():
                    self.receive_requested.clear()
                    try:
                        _run(companion_command(adb, serial, PC_RECEIVE), timeout=15)
                        self._status("投球通知の受信開始を要求しました（下の投球USBの状態を確認）")
                    except (OSError, RuntimeError, subprocess.SubprocessError):
                        self._status("投球通知の開始要求に失敗。Pixel v0.10またはスマホの受信開始を確認してください")
                    finally:
                        if not self.stop_event.is_set():
                            self.receive_ready.set()
                            self.emit("receive_available", None)
        except (OSError, RuntimeError, ValueError, subprocess.SubprocessError) as exc:
            self._status(f"一括起動失敗: {exc}" + (f" / ログ: {log_path}" if log_path else ""))
        finally:
            self.receive_ready.clear()
            self.receive_requested.clear()
            # Even a timed-out Android start may have been delivered. STOP
            # is idempotent and targets only auto-started Probe services.
            if attempted:
                try:
                    _run(companion_command(adb, serial, PC_STOP), timeout=8)
                except (OSError, RuntimeError, subprocess.SubprocessError):
                    cleanup_failed = True
                    self._status("Pixelへの停止通知に失敗。スマホ側でPC連携・画像転送・投球通知を停止してください")
            if process is not None and process.poll() is None:
                try:
                    process.terminate()
                    process.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:
                        process.kill()
                        process.wait(timeout=3)
                    except (OSError, subprocess.TimeoutExpired):
                        cleanup_failed = True
                        self._status("scrcpyの停止を確認できません。ウィンドウを手動で閉じてください")
                except OSError as exc:
                    cleanup_failed = True
                    self._status(f"scrcpy終了確認失敗: {exc}")
            if self.stop_event.is_set() and not cleanup_failed:
                self._status("一括起動: 停止済み")
            self.emit("done", None)
