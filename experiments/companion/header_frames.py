"""Latest-frame PNG transport and local PC OCR for the official game's cropped header."""
from __future__ import annotations

import os
import re
import shutil
import socket
import struct
import subprocess
import time
import unicodedata
from dataclasses import dataclass
from pathlib import Path

DEVICE_CROP_PORT = 8766
MAGIC = b"DLC1"
FRAME = struct.Struct(">Qqqiiiiii")
MAX_PNG = 1_000_000
_ROUND = re.compile(r"(?<!\d)([1-9]\d?)\s*/\s*([1-9]\d?)\s*ROUND\b")
_GAMES = {"301": "301", "501": "501", "701": "701", "901": "901", "1101": "1101",
          "1501": "1501", "01": "01", "ZEROONE": "01", "COUNTUP": "COUNT-UP",
          "EAGLESEYE": "EAGLE'S EYE", "STANDARDCRICKET": "STANDARD CRICKET",
          "CRICKET": "STANDARD CRICKET"}


@dataclass(frozen=True)
class HeaderFrame:
    sequence: int
    epoch_ms: int
    elapsed_ns: int
    display_id: int
    width: int
    height: int
    crop_width: int
    crop_height: int
    png: bytes


def read_exact(sock: socket.socket, count: int) -> bytes:
    buf = bytearray()
    while len(buf) < count:
        chunk = sock.recv(count - len(buf))
        if not chunk:
            raise EOFError("画像転送が終了しました")
        buf.extend(chunk)
    return bytes(buf)


def read_header_frames(sock: socket.socket, on_heartbeat=None):
    if read_exact(sock, 4) != MAGIC:
        raise ValueError("画像転送プロトコルが一致しません")
    previous = 0
    while True:
        header = FRAME.unpack(read_exact(sock, FRAME.size))
        seq, epoch, tick, display, w, h, cw, ch, size = header
        if size == 0:
            if any(header):
                raise ValueError("不正なハートビート")
            if on_heartbeat is not None:
                on_heartbeat()
            continue
        if not (0 < size <= MAX_PNG and seq > previous and epoch > 0 and tick >= 0
                and display >= 0 and w > h > 0 and w * h <= 12_000_000
                and 0 < cw <= min(w, 512) and 0 < ch <= min(h, 512)):
            raise ValueError("画像フレームヘッダーが不正です")
        png = read_exact(sock, size)
        # Reject unexpected encodings and sizes before giving bytes to OCR.
        if (len(png) < 33 or png[:8] != b"\x89PNG\r\n\x1a\n"
                or png[12:16] != b"IHDR"
                or struct.unpack(">II", png[16:24]) != (cw, ch)):
            raise ValueError("画像サイズまたはPNG形式が不正です")
        previous = seq
        yield HeaderFrame(seq, epoch, tick, display, w, h, cw, ch, png)
        del png


@dataclass(frozen=True)
class GameHeader:
    mode: str | None
    round: int | None
    max_round: int | None

    @property
    def complete(self):
        return self.mode is not None and self.round is not None and self.max_round is not None


def _mode(text):
    key = re.sub(r"[\s\-'’_/]+", "", text.upper())
    return _GAMES.get(key)


def parse_header(text: str) -> GameHeader:
    """Do not infer a mode from arbitrary substrings or a score outside the title."""
    if len(text) > 500:
        return GameHeader(None, None, None)
    clean = unicodedata.normalize("NFKC", text).upper().strip()
    match = _ROUND.search(clean)
    r = n = None
    title = clean
    if match:
        a, b = map(int, match.groups())
        if a <= b:
            r, n = a, b
        title = clean[:match.start()].strip()
    mode = _mode(title)
    if mode is None:
        candidates = {_mode(line) for line in title.splitlines()} - {None}
        if len(candidates) == 1:
            mode = candidates.pop()
    return GameHeader(mode, r, n)


def parse_regions(title_text: str, round_text: str) -> GameHeader:
    """Keep the game title and round strip independent; never guess a numeric mode."""
    if max(len(title_text), len(round_text)) > 500:
        return GameHeader(None, None, None)
    title = unicodedata.normalize("NFKC", title_text).strip()
    strip = unicodedata.normalize("NFKC", round_text).upper().strip()
    match = _ROUND.search(strip)
    r = n = None
    if match:
        a, b = map(int, match.groups())
        if a <= b:
            r, n = a, b
    return GameHeader(_mode(title), r, n)


def header_regions(width: int, height: int):
    """Return (x, y, width, height) relative to the phone's cropped header."""
    right, middle, bottom = round(width * .96), round(height * .64), round(height * .96)
    if not (0 < right <= width and 0 < middle < bottom <= height):
        raise ValueError("OCR画像のサイズが小さすぎます")
    return (0, 0, right, middle), (0, middle, right, bottom - middle)


def split_header_png(png: bytes) -> tuple[bytes, bytes]:
    """Crop in memory. Use the existing PySide6 dependency in the desktop app."""
    try:
        from PySide6.QtCore import QByteArray, QBuffer, QIODevice
        from PySide6.QtGui import QImage
    except ImportError:
        # Also allow headless OCR tests in environments with Pillow but no Qt.
        from io import BytesIO
        from PIL import Image
        with Image.open(BytesIO(png)) as image:
            output = []
            for x, y, w, h in header_regions(*image.size):
                buffer = BytesIO()
                image.crop((x, y, x+w, y+h)).save(buffer, format="PNG")
                output.append(buffer.getvalue())
        return output[0], output[1]

    image = QImage.fromData(png, "PNG")
    if image.isNull():
        raise ValueError("OCR画像を読み込めません")
    output = []
    for x, y, w, h in header_regions(image.width(), image.height()):
        data = QByteArray()
        buffer = QBuffer(data)
        if not buffer.open(QIODevice.OpenModeFlag.WriteOnly):
            raise RuntimeError("OCR画像バッファを開けません")
        try:
            if not image.copy(x, y, w, h).save(buffer, "PNG"):
                raise RuntimeError("OCR画像の切り抜きに失敗しました")
        finally:
            buffer.close()
        output.append(bytes(data))
    return output[0], output[1]


class HeaderStability:
    """Two adjacent equal readings are evidence, not a game start/finish decision."""
    def __init__(self):
        self.reset()

    def reset(self):
        self.previous = None
        self.count = 0

    def accept(self, reading: GameHeader):
        if not reading.complete:
            self.reset()
            return None
        if reading == self.previous:
            self.count += 1
        else:
            self.previous = reading
            self.count = 1
        return reading if self.count >= 2 else None


def no_console():
    return {"creationflags": subprocess.CREATE_NO_WINDOW} if os.name == "nt" else {}


def locate_tesseract(explicit: str | None = None):
    if explicit:
        if Path(explicit).is_file():
            return str(Path(explicit).resolve())
        raise RuntimeError("指定したtesseract.exeが見つかりません")
    on_path = shutil.which("tesseract")
    if on_path:
        return on_path
    for variable, suffix in (("ProgramFiles", "Tesseract-OCR/tesseract.exe"),
                             ("ProgramFiles(x86)", "Tesseract-OCR/tesseract.exe"),
                             ("LOCALAPPDATA", "Programs/Tesseract-OCR/tesseract.exe")):
        root = os.environ.get(variable)
        if root:
            path = Path(root) / suffix
            if path.is_file():
                return str(path)
    raise RuntimeError("Tesseract未導入（またはパス未設定）")


def check_tesseract(engine: str):
    result = subprocess.run([engine, "--list-langs"], capture_output=True, timeout=6, **no_console())
    if result.returncode or "eng" not in result.stdout.decode("utf-8", errors="replace").splitlines():
        raise RuntimeError("Tesseractの英語認識データengが利用できません")


def _recognize_region(png: bytes, engine: str, psm: int) -> str:
    env = dict(os.environ)
    env.setdefault("OMP_THREAD_LIMIT", "1")
    result = subprocess.run([engine, "stdin", "stdout", "-l", "eng", "--psm", str(psm)],
                            input=png, capture_output=True, timeout=6, env=env, **no_console())
    if result.returncode:
        raise RuntimeError("Tesseract OCRに失敗しました。英語データengの導入を確認してください。")
    return result.stdout.decode("utf-8", errors="replace")


def recognize_png(png: bytes, engine: str) -> tuple[GameHeader, int]:
    """Recognize the differently sized title and round text in separate passes."""
    start = time.monotonic()
    title, round_strip = split_header_png(png)
    reading = parse_regions(_recognize_region(title, engine, 6),
                            _recognize_region(round_strip, engine, 7))
    return reading, round((time.monotonic() - start) * 1000)
