# DartsLab データ設計 v0.1（論理設計）
2026-12-22。物理DDLはPhase 1でこの文書とテストを基に作成する。必要以上の未使用テーブルは作らず、段階的に追加できるようにする。

## 原則
SQLiteによるオフライン優先。スコアの合計だけでなく1投と原イベントを保存する。生データ・確定投球・派生集計・訂正履歴を分け、計算ルール変更後も再計算可能とする。プレイヤーや日時で追跡できるが、個人ログをGit/公開先に送らない。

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
