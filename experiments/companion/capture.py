"""Mark actions using the Android device's clock, then obtain a local bugreport."""
import argparse
import json
import shutil
import subprocess
from datetime import datetime
from pathlib import Path
from zipfile import ZipFile, is_zipfile

LABELS = [
    ("idle", "公式アプリのメニューで何も触らず5秒待つ"),
    ("301", "メニューで301を選択・開始し、投げずに3秒待つ"),
    ("501", "メニューで501を選択・開始し、投げずに3秒待つ"),
    ("701", "メニューで701を選択・開始し、投げずに3秒待つ"),
    ("901", "メニューで901を選択・開始し、投げずに3秒待つ"),
    ("1101", "メニューで1101を選択・開始し、投げずに3秒待つ"),
    ("1501", "メニューで1501を選択・開始し、投げずに3秒待つ"),
    ("501-repeat", "メニューで501を再度選択・開始し、投げずに3秒待つ"),
    ("hit-control", "実際に2〜3投し、本体チェンジボタンを押す"),
]


def adb_prefix(adb: str, serial: str | None):
    return [adb, *(["-s", serial] if serial else [])]


def phone_clock(adb: list[str]) -> float:
    # Only the phone's own UNIX wall clock is compared to BTSnoop timestamps.
    # Android toybox date may not support %N; fall back to whole seconds.
    for fmt in ("+%s.%N", "+%s"):
        result = subprocess.run([*adb, "shell", "date", fmt], capture_output=True, text=True, check=True)
        try:
            return float(result.stdout.strip())
        except ValueError:
            pass
    raise RuntimeError("Android端末の時計を取得できません")


def save_markers(path: Path, markers: list[dict]):
    path.write_text(json.dumps(markers, ensure_ascii=False, indent=2), encoding="utf-8")


def run_capture(args):
    adb = adb_prefix(args.adb, args.serial)
    subprocess.run([*adb, "get-state"], check=True)
    root = Path("data/companion-probe") / datetime.now().strftime("capture-%Y%m%d-%H%M%S-%f")
    root.mkdir(parents=True)
    marker_path = root / "markers.json"
    markers = []
    print("注意: Bluetooth HCIスヌープログを「有効/Full」にしてからBluetoothをOFF→ON。")
    print("公式アプリで接続し、ボードと接続した時点からログを残してください。")
    print("この試験は画面を録画しません。バグレポートはPCに保存され、機器の他の診断情報も含み得ます。")
    print("操作できないモードは s でスキップ可。各測定前はメニューに戻す（hit-control以外）。")
    input("準備ができたら Enter: ")
    try:
        for label, instruction in LABELS:
            choice = input(f"\n[{label}] {instruction}\n開始 Enter ／ スキップ s: ").strip().lower()
            if choice == "s":
                continue
            begin = phone_clock(adb)
            print("計測中…スマホで操作し、待機後にEnter")
            input()
            end = phone_clock(adb)
            if end <= begin:
                raise RuntimeError("端末時計が進んでいません。再試験してください。")
            markers.append({"label": label, "start_epoch": begin, "end_epoch": end})
            save_markers(marker_path, markers)
            print(f"記録: {end-begin:.1f}秒")
    except KeyboardInterrupt:
        print("\n途中停止。保存済みの区間だけ取得します。")
    if not markers:
        print("計測区間がありません"); return
    input("最後の計測が終わりました。公式アプリでボードを切断し、Enter（ログ範囲確認用）: ")
    print("バグレポートは数分かかることがあります。端末側の許可ダイアログが出たら確認してください。")
    dest = root / "pixel-bugreport.zip"
    subprocess.run([*adb, "bugreport", str(dest.resolve())], check=True)
    if not is_zipfile(dest):
        raise RuntimeError(f"バグレポートZIPを確認できません: {dest}")
    print(f"マーカー: {marker_path}\nバグレポート: {dest}")
    print(f'次に実行: python -m experiments.companion.analyze "{dest}" --markers "{marker_path}" --address 自分のボードのMAC')


def main():
    parser = argparse.ArgumentParser(description="Pixel操作区間とHCIログを取得する実験")
    parser.add_argument("--adb", default="adb", help="adb.exe のパス（Android SDK platform-tools）")
    parser.add_argument("--serial", help="adb devices に出る対象端末ID（複数端末接続時）")
    args = parser.parse_args()
    if not shutil.which(args.adb):
        parser.exit(1, "adbが見つかりません。--adb で adb.exe を指定してください。\n")
    try:
        run_capture(args)
    except (OSError, RuntimeError, subprocess.CalledProcessError) as exc:
        parser.exit(1, f"取得失敗: {exc}\n")


if __name__ == "__main__":
    main()
