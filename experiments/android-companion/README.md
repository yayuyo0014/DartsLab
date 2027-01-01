# DartsLab Pixel Probe

Pixelで公式DARTSLIVE HOMEアプリを使いながら、同じAndroid端末上の別アプリで命中通知が受信できるか調べる小さな試験用アプリ。公式ゲームの画面、内部ファイル、カメラ、マイクは使わない。PCへの転送はUSB/ADBのローカル接続のみ。PCのBluetooth接続も不要。

## 起動（Windows / Android Studio）

1. Android Studioで `experiments/android-companion` フォルダ自体をOpen。既存DartsLabのPythonプロジェクトと別。
2. Gradle Syncを待つ。Android SDK Platform 35、JDK 17以上を使用。Gradle 8.11.1とAGP 8.10.1を指定済み。初回は依存のダウンロードが必要。
3. Pixelの「開発者向けオプション」→「ワイヤレスデバッグ」をONにして、Android Studioの「Pair Devices Using Wi-Fi」から自分のPixelとペア設定。スマホの映像出力を維持したままインストールできる構成を想定。USBデバッグでも可。
4. デバイスをPixelに指定してRun（緑の三角）。APKの直接配布はしない。

コマンドでビルドする場合は、このディレクトリで `gradlew.bat :app:assembleDebug`。JDKとAndroid SDKの設定が必要。Gradle Wrapperの配布物はGradle公式v8.11.1のもの（Apache-2.0、LICENSE-GRADLEを同梱）。Wrapper JAR・配布ZIPのSHA256は公式公開値に基づく。

## 同じPixelでの受信テスト

ユーザーの実機では公式アプリを先に接続し、その後Probeを起動すると命中、チェンジ、バックグラウンド受信、CSV書き出しに成功した。逆順は避ける。

1. 公式アプリで所有ボードに接続。外部モニターに公式ゲームを表示。
2. Pixel側で DartsLab Pixel Probe を開き、「付近のデバイス」を許可。通知許可は継続記録の表示用。
3. 「接続済みの機器を更新」→自分のDARTSLIVE HOMEを選択。
4. 「通知だけ受信する」。公式アプリで接続済みか確認して開始する。
5. 数投、本体チェンジを試す。公式画面とProbeの結果が同じかを確認する。Probeが受信しても公式画面が止まったら失敗。問題が出たらProbeを停止し、公式アプリを再接続。
6. Probeを裏に回しても記録されるか確認し、終わったら「受信を停止」または通知の停止ボタン。
7. 「最新CSVを書き出す」で保存先を選ぶ。Downloadsや自分のPCへ移せる場所に保存する。スマホ内だけでも完結可能。

既存GATT接続をAndroidのAPIで列挙し、対象のUUIDだけを購読する。公式アプリによるCCCD設定を維持するため、この試験ではリモートのdescriptor/characteristicを書き込まない。接続時のGATTサービス探索は行う。停止時に自身のGATTクライアントをcloseするだけで、明示的なdisconnectやペアリング解除はしない。公式アプリへの影響は実機で必ず確認する。

見つからない/通知が来ない場合も、共有不可能と断定しない。端末による共有の違い、CCCD設定、公式アプリの状態を後で検討する。自動再接続はしない。

## ログ

CSVにはsequence, utc_epoch_ms, elapsed_realtime_ns, kind, segment, raw_hexを保存。スマホの受信時刻を取得してから書き込み、同一ファイル内で間隔を計算可能。外れたダーツ、ゲーム種別、公式画面の得点はBLEの通知から勝手に推定しない。

アプリのprivate領域にセッションごとに保存し、停止後にユーザーが選んだ場所へ書き出せる。リアルタイム転送用にINTERNET権限を追加したが、サーバーはPixelの127.0.0.1だけに待受け、外部ネットワークへ送信しない。画面取得権限なし。CSVはGitに含めない。現段階のログは試験用で、既存DartsLabのゲーム成績に混ぜない。

## PCへのリアルタイム転送（USBデバッグ）

1. 更新後のProbe v0.2をAndroid Studioで再実行してPixelにインストールする（旧Probeは停止）。
2. 公式アプリで先にボードに接続し、Probeの「通知だけ受信する」を開始。
3. USBデバッグでPixelがPCにつながっていることを確認。PCのDartsLabルートディレクトリ（Androidプロジェクトフォルダではない）で以下を実行。

```powershell
python -m experiments.companion.receive_pixel
```

adbがPATHになければAndroid Studioの通常のSDK配置を自動検出する。見つからない場合だけ `--adb "C:\...\platform-tools\adb.exe"` を指定。複数のUSB端末がある場合は `--serial 端末ID` 。

Pixel側が「PCへリアルタイム転送中」となり、PCのターミナルに命中ごとの時刻、セグメント、投球間隔が即時に表示される。CSVの手動移行は不要。PC側でもGit除外済み `data/companion-probe/` に自動記録する。ファイルに保存する目的は欠落時の確認と将来の分析に利用するため。

通信はAndroidの127.0.0.1:8765とADBの一時ポート転送（`adb forward tcp:0 tcp:8765`）を利用。インターネットやWi-Fi、PCのBluetoothは不要。スマホの最初の512件までではなく、常に直近512件をメモリに保持し、PC再接続時に再送する。PC側はセッションIDと連番で重複を除外し、欠落を表示する。同一セッション・途切れていない隣接通知の間隔だけを計算し、10秒以上は注記、チェンジ/不明通知でリセットする。公式ゲームの投球順やMISSを確定するものではない。PC到着時刻は参考記録だけで、間隔計算には使わない。

PCのCtrl+Cで受信終了し、このプロセスが作成したADB転送だけ削除する。USBを抜いて再接続した場合はPCコマンドも再起動する。Probeを停止した瞬間に未転送だったデータ、512件以上の欠落、PC側終了を跨いだ重複には未対応なので、スマホ内CSVを引き続き残す。転送失敗時もスマホ内保存は継続する。

## ゲーム選択の通信調査

別途 [HCIの検証手順](../../docs/COMPANION_PROBE.md) のHCIログ解析を利用する。PixelのBluetooth→公式アプリの経路は維持し、PCはADB経由でスマホからデバッグログを受け取るのみ。ゲーム選択の情報がBLEに含まれない場合、GATT受信アプリからは直接識別できない。

## 開発状況

純Javaの通知デコーダのテスト（82セグメント・チェンジ・不正データ・16進変換）とTCPテスト（バッファ、即時送信、ハートビート、再接続）、Pythonの受信テスト4件・CSV読み取り1件は成功。v0.1はユーザーのPixel実機で命中・チェンジ・バックグラウンド・CSV書き出し確認済み。v0.2のAPKビルドおよび実機USB転送は未確認。ゲーム種別の自動推定、正式DB保存、カメラはまだ実装しない。
