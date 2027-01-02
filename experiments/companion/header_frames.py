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
import zlib
from dataclasses import dataclass, field, replace
from statistics import median
from pathlib import Path

DEVICE_CROP_PORT = 8766
MAGIC = b"DLC1"
MAGIC_V2 = b"DLC2"
FRAME = struct.Struct(">Qqqiiiiii")
FRAME_V2 = struct.Struct(">Qqqiiiiiiiii")
MAX_PNG = 1_000_000
_ROUND = re.compile(r"(?<!\d)([1-9]\d?)\s*/\s*([1-9]\d?)\s*\.?\s*ROUND\b")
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
    banner_png: bytes | None = None
    banner_width: int = 0
    banner_height: int = 0


def read_exact(sock: socket.socket, count: int) -> bytes:
    buf = bytearray()
    while len(buf) < count:
        chunk = sock.recv(count - len(buf))
        if not chunk:
            raise EOFError("画像転送が終了しました")
        buf.extend(chunk)
    return bytes(buf)


def _valid_png(png, width, height):
    return (len(png) >= 33 and png[:8] == b"\x89PNG\r\n\x1a\n"
            and png[12:16] == b"IHDR"
            and struct.unpack(">II", png[16:24]) == (width, height))


def read_header_frames(sock: socket.socket, on_heartbeat=None):
    magic = read_exact(sock, 4)
    if magic not in (MAGIC, MAGIC_V2):
        raise ValueError("画像転送プロトコルが一致しません")
    framing = FRAME_V2 if magic == MAGIC_V2 else FRAME
    previous = 0
    while True:
        header = framing.unpack(read_exact(sock, framing.size))
        seq, epoch, tick, display, w, h, cw, ch, size = header[:9]
        bw, bh, banner_size = header[9:] if magic == MAGIC_V2 else (0, 0, 0)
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
        if not ((bw, bh, banner_size) == (0, 0, 0)
                or (0 < banner_size <= MAX_PNG and 0 < bw <= min(w,512)
                    and 0 < bh <= min(h,512))):
            raise ValueError("演出画像ヘッダーが不正です")
        png = read_exact(sock, size)
        if not _valid_png(png, cw, ch):
            raise ValueError("画像サイズまたはPNG形式が不正です")
        banner = read_exact(sock, banner_size) if banner_size else None
        if banner is not None and not _valid_png(banner, bw, bh):
            raise ValueError("演出画像サイズまたはPNG形式が不正です")
        previous = seq
        yield HeaderFrame(seq, epoch, tick, display, w, h, cw, ch, png, banner, bw, bh)
        del png, banner


@dataclass(frozen=True)
class GameHeader:
    mode: str | None
    round: int | None
    max_round: int | None
    layout_hint: str = field(default="unknown", compare=False)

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


def _read_rgb(png: bytes):
    """Use the existing Qt dependency, or Pillow for headless tests."""
    try:
        from PySide6.QtGui import QImage
    except ImportError:
        from io import BytesIO
        from PIL import Image
        with Image.open(BytesIO(png)) as source:
            image = source.convert("RGB")
            return image.width, image.height, image.tobytes()
    image = QImage.fromData(png, "PNG")
    if image.isNull():
        raise ValueError("OCR画像を読み込めません")
    image = image.convertToFormat(QImage.Format.Format_RGB888)
    w, h, stride = image.width(), image.height(), image.bytesPerLine()
    pixels = bytes(image.bits())
    return w, h, b"".join(pixels[y*stride:y*stride+w*3] for y in range(h))


def _encode_png(w, h, pixels, channels=3):
    """Encode a small RGB or grayscale crop entirely in RAM."""
    def chunk(kind, data):
        return (struct.pack(">I", len(data)) + kind + data
                + struct.pack(">I", zlib.crc32(kind + data)))
    row = w * channels
    raw = b"".join(b"\x00" + pixels[y*row:(y+1)*row] for y in range(h))
    return (b"\x89PNG\r\n\x1a\n"
            + chunk(b"IHDR", struct.pack(">IIBBBBB", w, h, 8, 2 if channels == 3 else 0, 0, 0, 0))
            + chunk(b"IDAT", zlib.compress(raw, 3)) + chunk(b"IEND", b""))


def _crop_rgb(pixels, width, rect):
    x, y, w, h = rect
    return b"".join(pixels[(i*width+x)*3:(i*width+x+w)*3] for i in range(y, y+h))


def _sample(pixels, width, height, x0, y0, x1, y1):
    result = []
    for i in range(10):
        x = min(width-1, round((x0+(x1-x0)*i/9)*width))
        for j in range(10):
            y = min(height-1, round((y0+(y1-y0)*j/9)*height))
            off = (y*width+x)*3
            result.append(tuple(pixels[off:off+3]))
    return result


def classify_header_layout(width, height, pixels):
    """Color/geometry is only a screen hint, never a game identification."""
    top = _sample(pixels, width, height, .55, .15, .89, .54)
    rgb = tuple(round(median(p[i] for p in top)) for i in range(3))
    r, g, b = rgb
    if r >= 130 and r - max(g, b) >= 65:
        profile = "red_header"
    elif b >= 130 and b - r >= 65 and b - g >= 25:
        profile = "blue_header"
    else:
        return "unknown"
    def similarity(samples):
        return sum(max(abs(a-b) for a,b in zip(rgb,p)) <= 25 for p in samples) / len(samples)
    if similarity(top) < .65:
        return "unknown"
    lower = _sample(pixels, width, height, .55, .70, .89, .90)
    edge = _sample(pixels, width, height, .98, .15, .995, .54)
    # Menus have a full-width color banner continuing through the round strip.
    # A game ordinarily ends the title banner before both these regions.
    if similarity(lower) >= .72 and similarity(edge) >= .72:
        return "menu_like"
    return profile


def _white_text_png(width, height, pixels):
    """Extract light lettering, trim empty margins, and enlarge for OCR."""
    mask = bytearray(b"\xff" * (width*height))
    x0, y0, x1, y1 = width, height, -1, -1
    for y in range(height):
        for x in range(width):
            off = (y*width+x)*3
            if min(pixels[off:off+3]) >= 175:
                mask[y*width+x] = 0
                x0, y0, x1, y1 = min(x0,x), min(y0,y), max(x1,x), max(y1,y)
    if x1 < x0 or y1 < y0:
        return None
    # Reject a solid light patch rather than feeding it as a text glyph.
    if mask.count(0) > width*height*.45:
        return None
    inset = 12
    w, h = x1-x0+1 + 2*inset, y1-y0+1 + 2*inset
    expanded = bytearray(b"\xff" * (w*2*h*2))
    for y in range(y0,y1+1):
        row = mask[y*width+x0:y*width+x1+1]
        doubled = bytes(v for n in row for v in (n,n))
        start = ((y-y0+inset)*2)*(w*2) + inset*2
        expanded[start:start+len(doubled)] = doubled
        start += w*2
        expanded[start:start+len(doubled)] = doubled
    return _encode_png(w*2, h*2, expanded, channels=1)


@dataclass(frozen=True)
class HeaderImages:
    title: bytes
    round_strip: bytes
    layout: str
    enhanced_title: bytes | None = None


def prepare_header_png(png: bytes) -> HeaderImages:
    w, h, pixels = _read_rgb(png)
    title, strip = header_regions(w, h)
    layout = classify_header_layout(w, h, pixels)
    title_rgb = _crop_rgb(pixels, w, title)
    strip_rgb = _crop_rgb(pixels, w, strip)
    enhanced = (_white_text_png(title[2],title[3],title_rgb)
                if layout in ("blue_header","red_header") else None)
    return HeaderImages(_encode_png(title[2],title[3],title_rgb),
                        _encode_png(strip[2],strip[3],strip_rgb), layout, enhanced)


def split_header_png(png: bytes) -> tuple[bytes, bytes]:
    """Compatibility helper: return original title and round regions."""
    images = prepare_header_png(png)
    return images.title, images.round_strip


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
    """Use color to choose a text profile, never to infer a game name."""
    start = time.monotonic()
    images = prepare_header_png(png)
    # Always recognize the round independently; a menu's banner does not
    # contain a valid game round strip in the observed layouts.
    round_text = _recognize_region(images.round_strip, engine, 7)
    round_reading = parse_regions("", round_text)
    if images.layout == "menu_like" and round_reading.round is None:
        # Avoid mistaking menu labels or colored tiles for an actual game.
        reading = GameHeader(None, None, None, "menu_like")
        return reading, round((time.monotonic() - start) * 1000)

    # Keep the successful existing title method for 01 / other modes.
    # For blue, start with the higher-contrast two-line title instead.
    use_enhanced = images.layout == "blue_header" and images.enhanced_title is not None
    title_text = _recognize_region(images.enhanced_title if use_enhanced else images.title, engine, 6)
    reading = parse_regions(title_text, round_text)
    if reading.mode is None and use_enhanced:
        reading = parse_regions(_recognize_region(images.title, engine, 6), round_text)
    elif reading.mode is None and images.layout == "red_header" and images.enhanced_title is not None:
        reading = parse_regions(_recognize_region(images.enhanced_title, engine, 7), round_text)
    if reading.mode is None and images.layout != "menu_like":
        # The earlier combined layout worked for some multi-line headings.
        # Only use its title if it includes a real round and agrees with any
        # independently recognized round. Keep the independent round value.
        combined = parse_header(_recognize_region(png, engine, 6))
        if combined.complete and (reading.round is None or
                                   (reading.round, reading.max_round) ==
                                   (combined.round, combined.max_round)):
            reading = GameHeader(combined.mode, reading.round or combined.round,
                                 reading.max_round or combined.max_round)
    if images.layout == "menu_like":
        # If the text contradicts the color hint, trust a complete OCR
        # header; otherwise do not publish partial menu candidates.
        reading = (replace(reading, layout_hint="unknown") if reading.complete
                   else GameHeader(None, None, None, "menu_like"))
    else:
        reading = replace(reading, layout_hint=images.layout)
    return reading, round((time.monotonic() - start) * 1000)


@dataclass(frozen=True)
class BannerEvent:
    kind: str
    round: int | None = None

    @property
    def label(self):
        return f"ROUND {self.round}" if self.kind == "round" else self.kind.upper().replace("_", " ")


def parse_banner(text: str) -> BannerEvent | None:
    # Only exact known transition phrases, never numbers inside arbitrary text.
    if len(text) > 100:
        return None
    key = re.sub(r"\s+", "", unicodedata.normalize("NFKC", text).upper())
    if key == "CHANGE":
        return BannerEvent("change")
    if key == "BUST":
        return BannerEvent("bust")
    ends = {"ROUNDOVER": "round_over", "GAMESHOT": "game_shot",
            "GAMEOVER": "game_over", "FINISH": "finish"}
    if key in ends:
        return BannerEvent(ends[key])
    match = re.fullmatch(r"ROUND([1-9]\d?)", key)
    return BannerEvent("round", int(match.group(1))) if match else None


def recognize_banner(png: bytes, engine: str) -> tuple[BannerEvent | None, int]:
    """Read a detected white transition strip as one line."""
    start = time.monotonic()
    event = parse_banner(_recognize_region(png, engine, 7))
    return event, round((time.monotonic() - start) * 1000)


def recognize_frame(frame: HeaderFrame, engine: str) -> tuple[GameHeader, BannerEvent | None, int]:
    """Prefer a recognized transition banner to its blurred background header."""
    banner_ms = 0
    if frame.banner_png is not None:
        banner, banner_ms = recognize_banner(frame.banner_png, engine)
        if banner is not None:
            return GameHeader(None, None, None, "banner"), banner, banner_ms
    reading, elapsed = recognize_png(frame.png, engine)
    return reading, None, elapsed + banner_ms
