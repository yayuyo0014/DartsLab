# DartsLab

Windows向けの独自の非公式ダーツ練習・分析デスクトップアプリ（開発中）。
現在は **Phase 1A: 接続と命中テスト** のみ。ゲーム、3投/自動チェンジ、投球の訂正、履歴DB、スタッツなどは後段で追加予定。

## Windowsで起動

VS CodeでDartsLabフォルダを開き、Python 3.14の仮想環境を選択する。
初回準備（コマンドプロンプト）：

```cmd
python -m venv .venv
.venv\Scripts\activate.bat
python -m pip install -r requirements.txt
python main.py
```

既に仮想環境がある場合は作り直さず、アクティベートして起動する。
PowerShellの実行ポリシーに悩む場合も、仮想環境内のPythonを直接使える：
`.\.venv\Scripts\python.exe main.py`。

## 実機確認・操作

1. PCのBluetoothをオン。ダーツライブホームの電源を入れる。
2. スマートフォンの公式アプリとの接続を解除する。
3. 「機器を検索」を押し、約8秒待つ。リストの DARTSLIVE HOME を選んで「接続」。
4. インブル、アウターブル、S20、T20、D20を押し、表示されたエリアと通知を確認。実際に投げて命中表示・受信時刻・直前の命中からの間隔も確認。
5. チェンジボタンを押し、CHANGEが表示されて次の間隔がリセットされることを確認。
6. 切断・再検索・再接続ができるか確認する。前回アドレスは選択候補としてローカルに記憶する。自動再接続は未実装。
7. ボードなしでは、未接続状態の「テスト入力」の命中ボタン/プルダウンを使う。実際の投球ではなく、模擬通知として区別表示する。

注意：この段階は診断画面。3投制限・MISS・ゲームルール・データ永続化はまだない。診断上の得点は両ブル50点。間隔はBluetooth受信時刻の差であり、実際のリリース時刻・厳密な通信遅延ではない。10秒除外は将来の分析処理で実装するため、現在は生の間隔を表示する。公式アプリとの同時接続、USB通信は未確認/非対応。

## テスト

```cmd
python -m unittest discover -s tests -v
```

- app/core/events.py：受信形式と82種類の命中エリアを正規化
- app/core/diagnostics.py：診断用の命中数と受信間隔
- app/bluetooth/provider.py：BLE機器の検索、接続、通知購読
- app/bluetooth/controller.py：通信をバックグラウンドで実行し、Qtへシグナルを届ける
- app/ui/main_window.py：ユーザー操作と表示
- tests/：既知パケット、異常データ、時間、偽BLE機器の接続・切断テスト

仕様は [docs/SPEC.md](docs/SPEC.md)、[docs/DATABASE.md](docs/DATABASE.md)、[docs/ROADMAP.md](docs/ROADMAP.md) を参照。
このアプリは株式会社ダーツライブの公式製品ではなく、提携を示すものではありません。
