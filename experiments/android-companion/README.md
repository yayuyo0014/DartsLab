# DartsLab Pixel Probe

Pixelで公式DARTSLIVE HOMEアプリを使いながら、同じAndroid端末上の別アプリで命中通知が受信できるか調べる小さな試験用アプリ。公式ゲームの画面、内部ファイル、カメラ、マイク、ネットワークは使わない。PCのBluetooth接続も不要。

## 起動（Windows / Android Studio）

1. Android Studioで `experiments/android-companion` フォルダ自体をOpen。既存DartsLabのPythonプロジェクトと別。
2. Gradle Syncを待つ。Android SDK Platform 35、JDK 17以上を使用。Gradle 8.11.1とAGP 8.10.1を指定済み。初回は依存のダウンロードが必要。
3. Pixelの「開発者向けオプション」→「ワイヤレスデバッグ」をONにして、Android Studioの「Pair Devices Using Wi-Fi」から自分のPixelとペア設定。スマホの映像出力を維持したままインストールできる構成を想定。USBデバッグでも可。
4. デバイスをPixelに指定してRun（緑の三角）。APKの直接配布はしない。

コマンドでビルドする場合は、このディレクトリで `gradlew.bat :app:assembleDebug`。JDKとAndroid SDKの設定が必要。Gradle Wrapperの配布物はGradle公式v8.11.1のもの（Apache-2.0、LICENSE-GRADLEを同梱）。Wrapper JAR・配布ZIPのSHA256は公式公開値に基づく。

## 同じPixelでの受信テスト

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

アプリのprivate領域にセッションごとに保存し、停止後にユーザーが選んだ場所へ書き出せる。インターネット権限、画面取得権限なし。CSVはGitに含めない。現段階のログは試験用で、既存DartsLabのゲーム成績に混ぜない。

## ゲーム選択の通信調査

別途 [HCIの検証手順](../../docs/COMPANION_PROBE.md) のHCIログ解析を利用する。PixelのBluetooth→公式アプリの経路は維持し、PCはADB経由でスマホからデバッグログを受け取るのみ。ゲーム選択の情報がBLEに含まれない場合、GATT受信アプリからは直接識別できない。

## 開発状況

純Javaの通知デコーダのテスト（82セグメント・チェンジ・不正データ・16進変換）は成功。Android SDK/Gradleがない開発環境のためAPKビルドとPixel実機動作は未確認。PCへのリアルタイム転送、ゲーム種別の自動推定、正式DB保存、カメラはまだ実装しない。
