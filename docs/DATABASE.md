# DartsLab データ設計 v0.1（論理設計）
Phase 1Cの物理DDLは `app/database/schema.py` に定義。必要以上の未使用テーブルは作らず、段階的に追加できるようにする。

## 原則
SQLiteによるオフライン優先。スコアの合計だけでなく1投と原イベントを保存する。生データ・確定投球・派生集計・訂正履歴を分け、計算ルール変更後も再計算可能とする。プレイヤーや日時で追跡できるが、個人ログをGit/公開先に送らない。

## Phase 2A ゲーム用DB v1

診断用ファイルとは別に、同じディレクトリの `games.sqlite3` にゲーム用のスキーマを作る。診断用v1の既存データと制約は変更しない。各ファイルは独立した `user_version` と移行リストを使う。両方とも既存DBワーカーで同じアプリの排他ロック中に読み書きする。

- 1試合を1セッションとし、リトライは新しいUUIDを発行する。sessions.mode は実機が `game`、模擬が `simulation`。開始・終了UTCと状態を保存。完走は `completed`、途中終了は `abandoned`、次回DB初期化で残っていた `in_progress` は `interrupted` にする。
- games はセッションと1対1。種目、ソロ、設定ラウンド数、ブル点、チェンジ方式・待機時間、合計、総投数、ブル数、確定ラウンド数とその合計を保存。比率や平均は分母と分子から算出する。
- 下記の input_events / turns / throws / corrections / timeline_events の定義と書き込み処理を再利用する。元通知・投球・訂正とゲームの結果は1操作ごとに同じトランザクションで確定する。訂正では結果も更新し、完走後の取消では進行中に戻して終了時刻を解除する。
- `official_count_up` ビューで実機かつ完走したカウントアップだけを選択する。ホームはその最新5件を表示する。途中終了時の未使用枠は埋めない。診断履歴は従来どおり診断DBのみを参照する。

## Phase 1C 物理スキーマ v1

診断専用DB `diagnostics.sqlite3` をQtのローカルアプリデータ領域に作成する。下記6表だけを使用する。後述の論理モデルは将来のゲーム・練習を含む設計案。

| 表 | 保存する情報と関連 |
|---|---|
| sessions | 起動ごとのUUID。modeはdiagnosticに限定。開始・正常終了UTC、状態。セッションIDを単調時計の有効範囲にも使う |
| input_events | セッションIDと入力番号で一意。BLE・模擬・手動の区別、元バイト列、UTCと単調時計、デコード結果、受付結果、不明理由。無効・ロック中の通知も追記する |
| turns | セッションIDとラウンド番号で一意。順序確定フラグ、終了理由（途中はNULL）、時間の派生値を計算した際の閾値 |
| throws | ラウンドごとの表示枠slot、確定順position、元入力番号、受付順、入力元、命中コード・MISS・診断点、計測時刻、経過・間隔、境界と除外理由。元入力とラウンドは同じセッションに限定する複合外部キー |
| corrections | 操作、UTC、ラウンド番号、訂正前後のJSON。元入力の番号・命中コード・順序と境界を含む。全投取消後もセッションに紐付いて残る |
| timeline_events | 一時停止・再開、接続・切断・再接続、手動・自動チェンジ、早期終了、訂正の境界。UTC、単調時計、ラウンド番号と関連入力番号 |

### 記録と再判定

- `input_no` は無効通知も数える。投球の `sequence_no` は受け付けた投球だけを数え、取消後も詰めない。手動補正で追加した投球と自動補完には元通知がない。補完MISSの入力元は `inferred` とする。訂正した投球の元通知は変更しない。
- 命中は `SEGMENTS` の1～82のコードで保存し、内外Sを区別。MISSはコードNULLかつis_miss=1。未使用枠の行は作らない。順序不明時は全投のpositionをNULLとし、slotは表示にのみ使う。
- 計測可能な投球は `observed_ns` と元通知のUTCを参照。手動操作の時刻と未計測の投球を区別し、後者のobserved_nsはNULL。模擬時刻は入力元で識別できる。接続境界はtimeline_eventsと次の投球の `breaks_json` に残す。
- `elapsed_ns`、`interval_ns`、`excluded_json` は保存時点の派生値。履歴表示では同じセッション・ラウンド内で元通知、受付順、境界、現在の順序を復元し、Phase 1Bの `analyze` を現在の閾値で実行する。単調時計を起動間で差し引かない。

### 書き込み・終了・移行

- SQLite接続は専用スレッドが所有。FIFOで読み書きし、外部キー有効、同期設定FULL、通常のロールバックジャーナルを使用。1操作ごとに元通知・変更ラウンド・訂正・境界を同じトランザクションで確定する。現在の投球行だけを対象ラウンド単位で入れ替える。全投取消時には空のラウンドも取り除く。
- 同じDBを開く別のアプリが稼働中の記録を中断扱いしないよう、初期化前から接続終了まで `QLockFile` で排他する。保存失敗時はロールバックし、欠けた元入力を参照する後続の保存も停止。画面で警告する。
- 正常終了ではBLE停止後に保存キューを処理し、未確定ラウンドありなら `incomplete`、なしなら `closed`。次回起動時に残っている `active` は終了時刻を推定せず `interrupted` にする。いずれも過去の履歴は閲覧専用。強制終了時は最後の確定分まで保持される。
- バージョンはSQLiteの `PRAGMA user_version` を使用。次版は `MIGRATIONS` の末尾にSQLを追加する。旧版のDBは移行前に同じディレクトリへSQLiteのバックアップAPIで複製し、DDLと版番号を一括確定する。失敗時は変更を取り消す。未知の新版や未識別の非空DBには書き込まない。
- 診断データとバックアップの自動削除・保持期間の設定は未実装。DB、ロックファイル、バックアップをGitに含めない。

## 論理モデル
| テーブル候補 | 主な項目/役割 |
|---|---|
| players | id, display_name, avatar_path, kind(human/guest/cpu/replay), created_at, archived_at。ローカルIDを安定化 |
| sessions | id, owner_player_id, started_at, ended_at, status, note。複数ゲーム・練習を収容 |
| games | id, session_id, mode(game/practice), game_type, match_kind(solo/local_human/online_human/cpu/replay), status(in_progress/completed/abandoned/interrupted), started_at, ended_at, rules_snapshot, rules_version, result_revision |
| game_players | id, game_id, player_id, team_id/seat, start_score, handicap_snapshot, result。対戦ごとの参加者 |
| turns | id, game_id, game_player_id, round_no, turn_order, status, order_known, close_reason, start_state/score。各プレイヤーの1ターン（3投以下） |
| input_events | id, game_id nullable, sequence_no, source(ble/manual/simulator/cpu/replay), event_kind, raw_payload, received_utc, monotonic_ns nullable, clock_epoch_id nullable, connection_epoch_id nullable, decoded_segment nullable, disposition/reason。原イベントは訂正で上書きしない |
| throws | id, turn_id, source_event_id nullable, position nullable, known_order, actual_segment nullable, target_definition nullable, source, occurrence_utc nullable, observed_monotonic_ns nullable, clock_epoch_id nullable, connection_epoch_id nullable, score_raw, score_committed, effective_marks, validity, void_reason, is_miss, timestamp_quality。確定した論理投球の現行状態 |
| corrections | id, game_id, throw_id/turn_id, operation, before_json, after_json, created_at, actor, note。追加/取消/命中訂正/順番訂正を追跡 |
| timeline_events | id, session_id/game_id, event_kind(pause/resume/disconnect/reconnect/change/finish等), received_utc, monotonic_ns/clock_epoch_id, details。入力不可の境界と再構築に利用 |
| comparison_projects | id, player_id, name, note, selected_metrics/preferences, created_at |
| comparison_conditions | id, project_id, name, note, archived_at |
| comparison_assignments | id, condition_id, game_player_id/turn_id/throw_id等の適用先、条件名スナップショット。重複/変更の優先順位を明文化 |
| training_menu / items | メニューの名称、順番、練習種類、パラメータ（後段） |
| media_records | id, session/game/player, local_path, captured_start_utc, clock_epoch_id, sync_offset, duration, status（後段） |
| settings | key, value, version。接続機器、閾値、表示、アセット等。秘密情報は入れない |
| schema_migrations / derived_cache | 移行バージョン・計算バージョン/集計キャッシュ（後者は再生成可能、後段） |

## 具体的な保存規則
- DB内部はUTC日時を保存し、画面でPCのローカル時刻（日本ではJST、少なくとも分、投球ログはミリ秒まで）へ変換。日別集計のタイムゾーン/営業日基準を明示。
- 単調時計はプロセス/計測クロックのエポック内で比較する。再起動後の数値をそのまま引き算しない。受信した実際の時刻と、手動入力した時刻を区別する。同期に利用できる時刻の品質フラグを持つ。
- actual_segment は S1_INNER 等/ S1_OUTER / D1 / T1 / INNER_BULL / OUTER_BULL / MISS 等の正規化された値。unknownや未使用とMISSを区別。曖昧な命中は分析に含めない。
- 狙いが不明ならNULL。ブル・数字・リング等のターゲット定義を当時の実際の設定として保持。公式の統計集計と狙いベースの分析を別にする。
- position は確定したラウンド内投球順（1..3）。順序不明のMISSは未確定として保存し、表示順は計測順と区別。訂正で確定後も不明な時刻はNULL。0点のMISSとバーストで得点無効の命中を区別する。
- イベント受信時は順序・セグメント・時刻を先に確保。データ保全はなるべく早くトランザクションで実行し、GUIを塞がない。結果反映/ゲーム進行と論理投球の保存を整合させ、失敗をユーザーに知らせる。
- 有効投球ごとに即時コミット。入力待機中/切断/未知の通知は誤ってthrowにしない。raw_eventにdispositionを保存できる。ログ保存範囲と保持期間は設定可能、不要なデバッグ情報の長期保存を避ける。
- 訂正は生通知を残し、論理投球を更新/無効化して履歴を記録。同一ゲームの後続ターン、残点、勝敗、BUST、統計を再構築。再構築できない操作は中断し説明する。取消や異なる順番から未知の時刻を生成しない。
- 未完了・中断ゲームも残す。Rt/勝率には不適格、練習分析は実測した有効投球を利用可能。再起動後の未完了ゲームの復帰は初期段階で整合性を検証する。
- 10秒以上や不明順序、停止/切断/クロック境界を跨ぐ間隔、取消等を投球間隔の除外理由として再判定できる。閾値は分析条件であり、ゲームの有効性とは別。テンポ測定は未知時刻を挟む区間を除外。
- 01/CRスコアとゲーム種別、完了時刻、Rt対象の条件や計算版を保持する。集計キャッシュは正本でなく、訂正や計算方法変更に伴い再計算/無効化。生データは保持方針・ユーザーの削除操作に従う（通常の訂正では削除しない）。
- 条件比較の条件値は投球時点の適用範囲を保存し、条件名の後日変更を扱える。比較プロジェクトの削除/アーカイブがゲームの記録を壊さない。

## 実装方針
- 主キー/外部キー、CHECK/UNIQUE、foreign_keys=ON。game_id, player_id, date, turn_order, source_event_id 等の実用インデックス。再構築できる関係を維持する。
- 接続のスレッド所有権を守り、DB書き込みは直列化。短いトランザクションと整合性のテスト。WALの採否は実運用で確認。
- IDは将来のローカル/クラウド同期に衝突しない安定ID。同期自体は後段。
- ファイルはWindowsのアプリデータディレクトリ内等、明示的なローカル保存場所を使う案。SQLite本体とWAL/SHM、録画、ログ、CSVをGitに含めない。バックアップ/復元は整合したスナップショットを使用。移行前はバックアップ。
- 初期版の必須テーブルは players/sessions/games/game_players/turns/input_events/throws/corrections/timeline_events/settings/schema_migrations のうち実装範囲に必要なものだけ。未確定の物理DDLはテストとともにレビューする。
