# 併用型DartsLabの予備検証（画面録画なし）

目的は、購入済みのDARTSLIVE HOMEとPixel上の公式アプリを使いながら、独立した分析に必要なデータが取れるか確かめること。ゲーム本体・既存DB・公式アプリは変更しない。公式サーバーにも接続しない。

## 1. Pixel上の同時受信（ユーザーの希望する構成）
2027-01-01: PCはダーツボードに直接接続しない。公式アプリをPixelの外部ディスプレイに表示しながら、同じPixel内の別GATTクライアントで通知を受け取る。専用試験アプリ [DartsLab Pixel Probe](../experiments/android-companion/README.md) を用意した。Android Studioで開き、同一端末内の通知共有とCSV保存を検証する。v0.1についてユーザーのPixelで命中・チェンジ・バックグラウンド受信・CSV書き出しに成功。公式アプリを先に接続してからProbeを開始する。

CSVをPCに移した場合、`python -m experiments.companion.read_pixel ファイル.csv` で確認できる。v0.2にUSB/ADBによるリアルタイム転送を追加。PCで `python -m experiments.companion.receive_pixel` を起動する。スマホ側の待受は127.0.0.1のみ、連番とセッションIDで再接続時の重複を除外する。Javaのループバック送信、Pythonの受信、両者の実TCP結合テスト成功。v0.2について2027-01-01にユーザーがPixel→WindowsのUSBリアルタイム受信を確認。

### 旧案：PC直結の同時受信（今回の運用では行わない）

公式アプリをPixelのデスクトップモードで起動し、所有ボードに接続。実機の公式ゲーム画面を表示してから、DartsLabフォルダのターミナル（既存 .venv）で以下を実行。

```powershell
python -m experiments.companion.listen --seconds 60
```

検索に出ない場合は、以前自分のPCで確認したボードのMACアドレスを `--address` に指定する。以下は架空のアドレスなので置き換える。

```powershell
python -m experiments.companion.listen --address 12:34:56:78:9A:BC --seconds 60
```

PCと公式アプリの両方で同じ3投とチェンジが確認できれば直接併用の候補。PCに通知が来ても公式が切断されたら成功ではない。PCに接続できない、ボードが検索結果に出ない場合は、無理に再接続を繰り返さず試験終了。公式アプリの接続状態を確認して必要なら再接続する。このコマンドは通知購読（CCCD設定）以外の独自コマンドを送らない。ログには時刻、命中、元通知を保存する。

### PC直結できない場合の同一Pixelでの試験

別アプリからAndroidが共有するGATT接続を利用できる可能性がある。先に無償の [nRF Connect for Mobile](https://play.google.com/store/apps/details?id=no.nordicsemi.android.mcp) をインストールし、公式アプリを外部画面で起動したまま、スマホ側でnRF Connectを開く。ボードを検索、または接続済み/登録済み機器から選べる場合に接続し、CLIENTのCharacteristic `6e40fff6-b5a3-f393-e0a9-e50e24dcca9e` の通知を有効にする。公式アプリの表示も維持された状態で3投を試す。未知の値の書き込み、DFU、ファームウェア変更、他機器への接続はしない。

- 成功: 次段階でAndroidの小型受信・転送アプリを作る（専用試験プロジェクトを利用。APKビルドは未検証）。
- 失敗: 検索に出ないだけでは共有GATT不可とは断定できない。Androidの接続済みGATT機器を列挙する専用検証アプリを次に検討する。
- 参考: [Android BLE通知API](https://developer.android.com/develop/connectivity/bluetooth/ble/transfer-ble-data) / [BluetoothManager](https://developer.android.com/reference/android/bluetooth/BluetoothManager)

## 2. ゲーム選択にBLEが使われるか（HCIログを後から比較）

ゲームを選ぶ操作自体はボードの通知とは別。2027-01-01に所有ボードでHCIの比較に成功。301〜1501の開始操作中に同一内容のATT書き込みを観測したが、ゲーム番号ごとの固有値は確認できなかった。送信回数も重複し、ゲームモード識別には使えない。本実験は公式アプリの実行中にユーザー自身のPixelが収集した標準デバッグログだけを読む。公式アプリのコード、画面、音や内部データの取得はしない。

### Pixelの準備

1. 設定の開発者向けオプションで Bluetooth HCIスヌープログを有効（Fullが選べる場合はFull）にする。BluetoothをOFF→ONにする。公式アプリでボードに再接続。モニター出力はそのままでよい。
2. 開発者向けオプションでUSBデバッグまたはワイヤレスデバッグを有効にする。モニター接続でUSB端子を使用中なら同じWi-Fiのワイヤレスデバッグを推奨。
3. PCでADBを認識できるか確認。Android Studioの通常のSDK配置の例（PowerShell）。

```powershell
$adb = "$env:LOCALAPPDATA\Android\Sdk\platform-tools\adb.exe"
& $adb devices
```

ワイヤレスデバッグの場合、Pixelで「ペア設定コードによるデバイスのペア設定」画面を開き、表示されたIPとペア用ポートで `& $adb pair IP:ペア用ポート`。コードを入力し、ワイヤレスデバッグ画面の接続用IPとポートで `& $adb connect IP:接続用ポート`。ペア用と接続用のポートは違う場合がある。自分の端末のみ認証する。

### 操作を記録

```powershell
python -m experiments.companion.capture --adb "$adb"
```

指示に沿い、PC側のEnterで開始・終了を記録し、その間にスマホで操作する。301/501/701/901/1101/1501、501の再試行、待機、命中・チェンジを比較する。選択できないモードはスキップ可。ゲーム選択と開始が一続きのため、送信が見つかった場合は改めて選択だけ・開始だけに分けて検証する。測定の外でメニューに戻る。最後にボードを切断するよう指示される。バグレポート取得は数分程度かかることがある。

端末の時刻で区間を記録するので、PCとスマホの時計のずれを避ける。区間の境界に操作を詰めない。秒単位しか取得できない端末に備え、操作の前後に1秒以上余裕を置く。

### 解析

実験が表示したZIPとmarkers.jsonのパス、所有ボードのMACを指定する（下記は架空の例）。

```powershell
python -m experiments.companion.analyze "data/companion-probe/実験フォルダ/pixel-bugreport.zip" --markers "data/companion-probe/実験フォルダ/markers.json" --address 12:34:56:78:9A:BC
```

操作区間ごとに、スマホ→ボードのATT送信数・書き込み数、ボード→スマホの既知命中/CHANGE通知数を表示する。JSONとCSVも生成する。命中の陽性対照、接続区間、ログ範囲、欠落が確認できない場合は判定保留。固定ATTのみを扱い、EATTや未知通信は完全には検証できない。アドレスが変化した場合や接続開始がログにない場合も判定不能。送信ゼロが観測されても絶対に通信しないことの証明にはならない。ゲーム選択を自動認識できると断定しない。

標準HCIログはAndroidのアップデートや端末設定により取得できない場合がある。完全なH4形式のbtsnoop_hci.logを含むZIPまたは単体ログのみ対応。btsnoozのみ・フィルタ済みで陽性対照がないログは再試験する。

### プライバシー

HCIログとバグレポートには他のBluetooth機器、端末の状態等の情報が含まれる場合がある。ローカルの Git 除外済み `data/companion-probe/` に保存し、ZIPや生ログ全体を公開・アップロードしない。共有する場合は対象ボードの集計だけ（個人情報・アドレスは除去）。試験後はHCIスヌープログを無効にしBluetoothを再起動、不要なデバッグ許可も解除する。必要なくなった生ログは自分で削除する。

参考: [Android Bluetoothのデバッグ](https://source.android.com/docs/core/connect/bluetooth/verifying_debugging) / [ADB（ワイヤレスデバッグ）](https://developer.android.com/tools/adb)

## 3. ゲーム名を公開UI文字から取得できるか（任意・v0.3）

HCIの書き込み内容が各01ゲーム共通だった。ADB uiautomatorのダンプもデスクトップ・本体表示・設定アプリで取得に失敗したため、公式アプリが情報を公開しないことまでは断定しない。別サービスで [任意の文字情報検証](../experiments/android-companion/README.md#v03ゲーム名取得テスト任意) を用意した。公式アプリのパッケージ名に限定し、画像は取得しない。許可リストに一致する候補・件数・表示先のみメモリ表示、明示開始から3分で停止。画面ごとに3秒以上表示し、デスクトップと本体の取得を比較。純Javaの候補抽出・期限テスト成功。v0.3実機ではデスクトップモードの公式ルート3ノードを認識したが、501/701の開始操作中に文字情報を取得できなかった。v0.4ではユーザーの要望によりViewリソースID・クラス・クリック可能属性・イベント発生元を調べる。画像・入力内容は取得しない。純Java 64項目成功、v0.4実機でUnity系Activityを認識したが、表示7ノード・IDは汎用コンテナのみ・CLICK/SELECTなし。ゲームモード自動確定はしない。

## 4. 左上のみのOCR検証（v0.5）

ユーザーの要望変更により、画面録画ではなく公式ウィンドウを一時的に取得し、提供された501/クリケット画面に共通する左上21%×14.5%を端末内OCRする検証を追加した。独立したオプトインのユーザー補助サービス、1.2秒間隔・最大1件処理・3分制限、画像保存なし。外部画面の公式ウィンドウ限定、保護画面なら停止。ゲーム名・ラウンド・処理時間のみ診断表示。左上の位置は提供画像に基づく暫定値で、モデルや開始/終了・再試合の判定は未確認。 [使い方](../experiments/android-companion/README.md#v05左上だけの軽量ocr検証任意)。ML Kitは端末内推論だが利用・性能に関する統計をGoogleに送る場合がある。純Java57項目成功、APK/Pixel OCRの実機動作は未検証。

## 5. PC解析GUI・USB切り抜き画像転送（v0.6）

ユーザー希望により端末内ML Kitを取り除き、切り抜き画像のみをPCへUSB送信しTesseractでローカルOCRする。DartsLabAnalysis.pywを新設し既存 .venv のPySide6 GUIで投球受信と画像/OCR候補を同時確認できる。別ポート・別スレッドで画像転送、OCR遅延が投球通知の受信を妨げない設計。画像はメモリのみ、最大1件待ち、3分制限、PC未接続時は撮影しない。WindowsではTesseractを初回導入（engモデル）。ライブGUIの数値は通知ベースの診断で正式成績ではない。生投球通知とOCR候補は別CSV。ゲーム自動開始/終了/再試合・正式成績DB・フォーム分析は次段階。Linuxで純Java転送、Python新規8件と既存受信5件、実Tesseractの合成画像認識を確認。Windows GUI、USB/Android実機は未確認。[実機手順](../experiments/android-companion/README.md#v06pc解析アプリと切り抜き画像usb転送現在)。

### v0.6 PC側OCR改善

Windows GUI起動とクリケット認識はユーザー確認済みだが、701は認識されなかった。提供された501/701/クリケット画像で検証すると、同一範囲でも数値タイトルの大きな1行とラウンドの小さな1行を同時に読む方式では01タイトルを誤認識した。PC側でタイトル行とラウンド帯を別々に切り抜き、それぞれPSM 6・7でOCRする。従来の転送範囲は不変。Linuxの実Tesseractで3画像すべてゲーム名と1/15ラウンドを認識（約0.45～0.62秒/フレーム、Pillow経由）。PC解析12件、既存受信5件成功。WindowsのPySide6経由および今回の実機接続は再確認待ち。他のモード・解像度・スキン・ゲーム開始/終了の自動確定は未確認。提供画像は保存・コミットしない。Android側の再ビルドは不要。

## 結果の判断と次段階

- 直接または同一Pixelで同時通知が得られる → 受信ソースを分離したDartsLabの分析モードへ。
- ゲーム開始・選択に再現可能な識別情報がある → 追加調査で対応関係を確認し、取りこぼし対策を設計。
- 送信がない、あるいは識別できない → 公開UI文字の検証へ。文字/IDの取得で判別できなかったため、ユーザー希望の左上の一時OCRを実機検証する。画面録画は行わない。
- ゲームの開始/終了、訂正、外れた投球は別途記録方法が必要。今回の通信から勝手に推測しない。
- カメラ、ゲームの再実装、分析DBの変更、本番スマホ転送アプリは未実装。

テスト: `python -m unittest discover -s tests -p test_companion_probe.py -v`。ダミーパケットでBTSnoop読み込み、ログ回転、他機器除外、分割L2CAP、通知・送信の集計、欠落検出、アドレスと接続ハンドルの再利用を検証。HCI実測およびPixel→WindowsのUSBリアルタイム受信はユーザー確認済み。v0.3/v0.4の公開UI文字・ID検証は実機実施済み、v0.5の左上OCRは実機確認待ち。
