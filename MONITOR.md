# Workflow watchdog（汎用、読み取り専用）

監視は通常の制作ロールとは別です。LLMを常時動かす必要はありません。固定したプロジェクト設定と認証済みの状態・実行インスタンス観測から、決定的に診断を生成します。本モジュールは Git ref、チケット、予約、モデル、ワーカー、外部課金に**一切変更を加えません**。

## 導入と能力確認

同じ信頼済みソース版を使用すること。新しい作品固有のコードは不要です。

```sh
python -m studio.monitor --capabilities
python -m studio.dispatch capabilities --config PROJECT.json
python tests/monitor_test.py
node tests/monitor_connector_test.js
python tests/dispatch_capabilities.py
```

- `workflow_monitor` は共通機能。現在の能力は `studio.monitor --capabilities`、共通capability宣言で確認。
- 実インスタンス数の確認には、プロジェクトを識別した最新の信頼済み実行アダプタの観測が必要です。未接続・古い・不完全な観測は `metrics.actual_running=null`。設定上限やGit上の「running」を実稼働数として推測しません。
- この導入で研究・制作・検査ロールの容量は変わりません。監視役は制御ループの外に置きます。

## 実行入口

```sh
python -m studio.monitor --config PROJECT.json < monitor-input.json > monitor-output.json
```

入力は1回分のスナップショットです。作品設定（既存 `Project`）を信頼済みのローカルファイルから読み込みます。スナップショットは同一refから読んだ完全なIssue・receipt内容であり、Issue本文はデータ扱いで実行しません。

```jsonc
{
  "snapshot": {
    "ref": "<確認済みstate-refの40桁commit SHA>",
    "captured_at": "2027-01-01T00:00:00Z",
    "board": { /* 実際の queue.json */ },
    "issues": { /* 既存 studio.control と同じIssue/notes辞書 */ }
  },
  "runtime": null,
  "expect_runtime": true,
  "previous": null,
  "thresholds": {"dispatch_stall_s": 180, "reminder_s": 1800}
}
```

- `runtime`: 実行アダプタの最新観測（下記）。初回未接続なら null。
- `expect_runtime=true`: 実稼働監視を本番で要求する場合。不明を異常として調査対象にします。false（初期値）なら不明を情報として表示します。
- `previous`: 直前の出力 `state`（最初は null）。信頼済み監視側の**プロジェクト別**ローカルファイルに原子的に保存し、次回渡してください。Gitやモデルに保存する必要はありません。設定 identity 変更時は旧状態を混ぜません。
- `thresholds`: 秒数（`repeat_terminal_count` だけ件数）。未指定値は capability 出力の既定値。監視間隔・作業量に合わせて調整します。
- `--now 2027-01-01T00:00:00Z` は再現試験用。通常監視では指定せず時計の時刻を用います。

認証済みの実行機で `gh` を使う場合は、完全なスナップショットをGETのみで収集できます。

```sh
python -m studio.monitor --config PROJECT.json --github-read < monitor-input-without-snapshot.json
```

この場合もruntimeとpreviousは別途渡します。refと基準branchは再確認され、取得エラーは観測不能として扱います。書き込み許可の取得や `dispatch tick` は行いません。

GitHubコネクタに接続したホストでは `launcher/monitor_connector.js` を使用できます。既存コネクタの `api.get(path)` と `api.board(repository, commit_sha)`（ref固定のGET）、信頼済みローカル `inspect(payload)`（上記CLIのstdin/stdout JSON）を注入します。private repo確認、ref/basis照合、全コメントの件数照合を行い、全てGETです。ネットワーク・認証が使えない環境では観測エラーを判定し、旧通知の誤解消を防ぎます。

## 実インスタンス観測アダプタ

```json
{
  "project": "<Project.identity>",
  "observed_at": "2027-01-01T00:00:00Z",
  "coverage": "complete",
  "mode": "normal",
  "actors": [
    {
      "job": "<キューで払い出されたjob ID>",
      "thread": "<実行インスタンスID/確定actor>",
      "role": "worker",
      "state": "running",
      "started_at": "2026-12-31T23:59:00Z",
      "heartbeat_at": "2026-12-31T23:59:40Z"
    }
  ]
}
```

- `coverage=complete` は**当該作品の全実行担当・実インスタンスが観測されたことをホストが証明できる場合のみ**。別機/別タスクの一部なら partial。実行一覧を埋めるためにGitのrunning行をコピーしない。
- role は research/worker/review。state は starting/running/succeeded/failed/stopped/unknown。終端済みでまだcallback未処理のjobも観測リストに含める。時刻はタイムゾーン付き。
- started_at / heartbeat_at / ended_at は実際に観測できる場合のみ。heartbeatが無い環境で機械的に「現在時刻」を補うことは禁止。未接続・古い・不明状態はunknown。
- mode は normal/paused/migration/quota_wait/offline。normal以外は信頼済みの具体的な `mode_reason` を必須とし、Issue本文の文言から推測しない。観測が古ければ当該理由を利用しない。
- `launcher.monitor_adapter.local_host_inventory(host, project)` は既存 `component_host.Host` の実プロセス `poll()` を読み取ります。partialが既定で、単独ホストと確認済みならcompleteを指定可能。監視周期の読み取りアダプタとして呼ぶだけで、プロセスの起動/停止は行いません。
- Dot等の別環境では実タスクIDと確定actor/jobを結び付けたアダプタを用意し、上記エンベロープとして渡します。接続状態を確認できない場合はnull／partialとします。

## 出力・異常時の役割

- `metrics`: 上限・実稼働の確認精度・設定上の空き枠・永続assigned/running・schedulerが実際に許可するeligible・待機件数・対象job・予約・state seq/basis。UIは `actual_running=null` を「不明」と表示すること。nominal_freeは空き枠だけであって、依存排他や全体排他を含む可否はeligibleで判断。
- `findings[]`: code / severity / subject / evidence / recommended_action。正常待機はinfo。警告/異常だけがinvestigate=true。
- `notifications[]`: raised / changed / reminder / cleared。過去の同一状態は通知間隔内に繰り返さない。観測不能になった過去の警告は解消とみなさず `unverified_alert_ids` に残す。
- `diagnose[]`: 新しい・変化した・再通知時期になった警告の具体的な材料を監視AIに渡す入口です。空ならLLMを起動しない。異常が解消した事実も `notifications` で表示できます。監視AIの結論そのものは作業の起動/予約の解放/モデル採用を許可するものではありません。

観測範囲：

| 区分 | 判定 |
|---|---|
| ELIGIBLE_NOT_DISPATCHED | 同じscheduler条件で役割に実際のeligibleがあり、連続観測と確認済みclaim履歴から未dispatch時間を判定。予約競合/容量不足/全体排他/明示停止を除外 |
| ASSIGNMENT_NOT_STARTED | 割当済み・永続start無しの長期化 |
| RUNNING_INSTANCE_MISSING | 完全な実行観測で二回以上にわたり永続runningの実actorが見つからない |
| INSTANCE_IDENTITY_MISMATCH / ORPHAN_INSTANCE / DUPLICATE_RUNNING_ACTOR | job/actor/roleの照合、余分な実行、重複actor |
| TERMINAL_CALLBACK_MISSING / INSTANCE_START_STALLED / ACTOR_HEARTBEAT_STALE | 終端未callback、起動停滞、実heartbeatの鮮度 |
| RUNNING_STAGE_LONG / REVIEW_WAIT_LONG / RESERVATION_LONG | 段階時間・候補待ち・保護予約の滞留。長時間作業そのものは必ずしも失敗ではない |
| PENDING_RECEIPT / RECEIPT_INCONSISTENT | 真に未投稿のpendingのみ（投稿済みのboard.pendingが残っていても正常） |
| RESERVATION_OVERLAP / CORRUPT / CONFIG_MISMATCH / INCONSISTENT_JOB | 既存Queueの厳格なsnapshot整合性検査を利用 |
| ACTUAL_CAPACITY_EXCEEDED / ACTUAL_WHOLE_CONFLICT | 観測された実モデルレーンが設定上限/全体排他と矛盾 |
| REPEATED_HOLD_REVISE | 同一票の直近N件、レビュー成功以降の保留・失敗・競合・再修正。認証済みcanonical receiptを重複除外。古い歴史の独立ハッシュチェーン証明ではない |
| ACTUAL_INSTANCE_UNKNOWN / CONTROLLER_WAIT / WORK_WAITING | 未接続・正常待機・明示的quota制限/移行/停止。実行アダプタを要求したときだけ未知を警告 |

監視結果は修復・releaseの許可にはなりません。異常時は先に最新state ref、job/actor、receiptを再確認し、既存の正規CLIと操作者の権限・確認ルールで対応します。本機能は自動release、grantの書換、確定していないcallbackの再送、課金、他作品の起動、モデル採用を一切行いません。

## 検証範囲

正常/異常のローカル再現はテストで実際のQueue遷移と正規CLIを使用。監視そのものはモデルを開かず、Blenderの表示品質や3Dの幾何を評価しません。完全な外部サービス接続や実LLM起動は導入先ごとの認証済みアダプタが必要です。試験fixtureは非本番の設定とデータのみを使用します。

## 実行ホストとの接続（ローカル標準アダプタ）

`python -m launcher.component_host --config PROJECT.json --roles ROLES.json
--runtime-out /private-path/runtime.json` が、実際に管理しているプロセスの
観測を原子的に保存します。終端したプロセスはcallback確定前にも観測されます。
確定不能時はpausedとして停止し、既存のreceiptと照合します。継続的な
heartbeatを生成するものではありません。

`python -m launcher.monitor_service --config PROJECT.json --state
/private-path/monitor-state.json --runtime /private-path/runtime.json
--expect-runtime --interval 30` はGETのみの観測を反復し、直前の出力stateを
原子的に保存します。intervalなしは一回です。出力のdiagnoseを別の許可済み
調査役へ渡して原因を調べ、notificationsで通知の重複を抑制します。
監視自身はその調査役の起動、制御修復、予約解放を行いません。
生の出力を公開repoへ記録しないでください。


## Streaming inspection publication

The same verified queue status includes `outbox` and monitor metrics expose
the same counts: publishing batches, findings waiting/posting/created and
legacy created receipts not yet registered as durable heads. A confirmed
individual receipt can be screened/researched and assigned before its
batch completes. The scheduler alternates a downstream admission and a
publication step when feasible; eligible work and publication can coexist.
A posting record whose exact owner Issue is already present is normal
reconciliation (info), not an indication to blindly retry. Missing,
conflicting or multiple uncertain posting receipts require repair and
suppress new claims. An unposted formal discovery comment continues to
use the existing pending-receipt safety stop. The monitor never creates
or reposts an Issue.

### Measuring dispatch

The ordinary monitor CLI adds `metrics.flow`. Each role reports its configured
limit, occupied claims, observed running count and actual running count. A
partial inventory cannot establish an actual count. Research headroom uses
the scheduler's exact ready-plus-inflight formula. A zero headroom can
coincide with other constraints. Counts and adjacent receipt intervals
cover the preceding hour of available ticket history, omitting invalid
histories and excluding standalone inspection events. Percentiles use
nearest rank. A queue start is a record, not proof of a provider process.
The observed start interval uses only current matching job/role/thread
observations with a start timestamp. Null means no sample. These measures
are diagnostic and do not create or release grants.

### Direct worker timing

A worker claim may start a read-only planning turn. It occupies one worker
slot. Its reservation starts only at the confirmed `worker_prepared` event.
The flow report separates `worker_prepared`, `worker_research`,
`planning_wait` and `planning_hold`. The `planning_to_decision` distribution
uses consecutive start and decision records for the same planning job.
`whole_claims` counts whole-model reservations, excluding grantless planning.
