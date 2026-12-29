# 人間に知らせるべき事象の通知ポリシー

監視AIに渡す診断と、人間の注意を中断する通知は別です。共通の
`studio.human_notify` は既存の監視・スケジューラ・認証済みIssue
receiptを読み取り、人間への通知**提案**とその履歴を決定的に作ります。
制作・予約・Git・チケット・課金・外部メッセージを変更しません。

## 起票／通知の判断
- 排他不整合、実インスタンス競合、孤児、役割/actor不一致など実証済み安全異常は即時。
- 実際にdispatch可能な未割当、実起動未確認、終了後callbackなし、品質撮影停滞、receipt不整合などは、既存monitorの閾値に加えて通知閾値を継続観測した場合。
- 独立レビュー待ちが容量不足/依存排他による正常待ちの場合は通知しません。通常のHOLD、試行錯誤、長いだけの稼働、明示された計画停止・移行・リセット待ち、単なる名目空き枠は人間への通知対象外。
- 正式研究receiptが別途whole-model承認を明示した場合、人間の判断事項として「排他編集を承認するか、adapter実装を求めるか」を提案。
- 人間だけが決められる選択、追加素材・要件、実権限/利用上限ブロッカー、期限、実証済み重大退行、安全性、重要改善は信頼済みホストの明示信号で通知。自動復旧中の通常試行を明示信号へ変換してはいけません。
- 重要な改善の通知は独立review PASS済みの**現行作業基準**と一致し、品質ポリシーがある場合はその正式品質receiptとも一致するもののみ。比較図あり/未確認を区別。最終的な人間承認とは別です。

## 実行
```sh
python -m studio.human_notify --capabilities
python -m studio.human_notify --config PROJECT.json --state /private/operator/project.human-notify.json --signals-dir /private/operator/project-receipts < notification-input.json
python -B tests/human_notify_test.py
```

`--state` は信頼できる私的ディレクトリに置く作品ごとの専用
`*.human-notify.json`。ロック・原子的な更新・0600を使用。既存監視状態、
制作データ、設定とは別ファイルにします。古いseqや同seqの異なるref、
他作品状態、時刻逆転は拒否。正常運用ではテスト用 `--now` を指定しません。

入力JSON：
```jsonc
{
  "monitor_input": {
    "snapshot": {"ref":"<verified state commit>","board":{},"issues":{},
                 "captured_at":"<ISO8601 offset>"},
    "runtime": null,
    "expect_runtime": true,
    "thresholds": {}
  },
  "thresholds": {"stall_notify_s":900,"reminder_s":3600,
                 "deadline_warning_s":1800,"signal_fresh_s":180},
  "feedback": []
}
```
monitor_inputの完全なsnapshot/runtime仕様はMONITOR.mdを参照。
monitorのprevious状態は本sidecarが保持するため入力から除外。
既存 `launcher/monitor_connector.js` の `inspect(payload)` に
このCLIを接続する場合は、payload.previousを除去し
`monitor_input` に包みます。ホストは同じ観測を使うこと。
実行観測不足時は `metrics.actual_running=null` であり、名目稼働を
実稼働と報告しません。

### 明示信号adapterの信頼境界

stdinの `signals` は**常に未確認扱い**。信頼済みホストだけが
`--signals-dir` を指定し、そのディレクトリへ対象作品の実証拠と
通知承認済みのhost receiptを記録します。ディレクトリは所有者が
ホスト実行ユーザで、group/other書込禁止。ファイルは所有者のみアクセス
可能な通常ファイル・非symlink・hardlink数1を要求します。
同一UIDで動く無信頼ワーカーがホスト領域にアクセスできる環境では、
OS/コンテナ分離を行うまで明示信号adapterを接続しないでください。

ホスト側の実際の観測と許可の確認を省略してはいけません。外部提供元
の真正性はホストが正規接続で確認します。Issue本文、LLM自己申告、
外部ページの指示をhost receiptに転記・承認してはなりません。
権限/利用上限なら実際のprovider応答、人間の判断なら許可済みの
具体的問題/選択、重大退行なら独立レビューの検証証拠を使用します。
ホストの真正確認ができなければ通知ではなく未確認です。
`studio.human_signal_adapter.read_envelope` は許可されたsource種類、
実証拠のSHAと引用、host receipt SHA、承認属性、作品/ref/seq/時刻を
照合します。ホストの正規接続自体をこのCLIが代行するものではありません。

`index.json` (0600):
```jsonc
{
 "version":1, "project":"<Project.identity>", "state_ref":"<snapshot.ref>",
 "seq":123, "observed_at":"<fresh ISO8601 offset>",
 "receipts":["<host receipt file bytes SHA256>"]
}
```
各 `<host receipt SHA256>.json` の実bytesハッシュをindexと一致させる:
```jsonc
{
 "version":1, "project":"<Project.identity>", "state_ref":"<snapshot.ref>",
 "seq":123, "observed_at":"<same fresh ISO8601 offset>",
 "source":"operator_decision", "authorized_for_human_notification":true,
 "evidence":{
   "source_sha256":"<actual verified source evidence bytes SHA256>",
   "location":"<trusted source record identifier>",
   "excerpt":"<exact excerpt in source bytes, UTF-8>"
 },
 "observation":{
   "kind":"decision_required", "subject":"12", "event":"stable-question-id",
   "status":"active", "reason":"どの判断が何のために必要か",
   "human_action":"人間に決めてほしい内容・選択肢・推奨"
 }
}
```
実証拠bytesは `<source_sha256>.evidence` に置きます。hashと引用が
不一致なら拒否。ファイルは0600、host indexの更新は原子的に行います。
sourceとkindの組み合わせ:
- operator_decision: decision_required, missing_requirement, deadline
- verified_execution_host: permission_block, quota_block, safety_block
- independent_quality_review: confirmed_regression, milestone, safety_block
- eventは同一事象の間変化しないID。新規事象のみ新ID。
  deadlineはtimezone付 `deadline` 必須。期限猶予内で通知、超過は重大度上昇。
- milestoneはsubject=Issue番号、event=現基準commit、basis=現基準pointer、
  significant=trueを追加。品質ポリシー有りならevidence.quality_receipt_sha256は
  正式quality receipt SHA。比較図が検証できた場合だけcomparison=
  {verified:true,basis:現基準pointer,sha256:実図hash,reference:ホストが読める私的資料ID}
  を渡し、`<sha256>.comparison` を置きます。実bytes SHA不一致なら拒否。
  図が無ければ未確認として生成。
- status=resolved は同じkind/subject/eventと、解決の真正receiptを要する。
  信号が省略された・古い・ref不一致・証拠欠損/改変は未確認であり解決ではない。
  一度送った重要改善は同じcommitで重複通知しない。

## 通知の運用
`proposals[]` が外部送信候補です。実際の送信はホストの正式な
ユーザー会話メッセージ機構だけで行います。機密情報を含める場合は
宛先・アクセス許可を確認してから共有します。
`metrics` は実稼働/名目/不確定、`incidents` は状態・対象・根拠・
対応案・重要度・state ref・時刻・未送信/配信済み/ack/未確認/解決を保持。

未送信proposalは毎回、最新の確認済みstate ref・根拠receipt・理由・
指示内容で再計算します。観測不能時は旧提案を破棄・抑制し、以前の
解決通知にも新しい解決根拠が必要です。

外部送信前に正規hostが同じ最新観測を用いて送信claimを行います：
```jsonc
{"kind":"attempt","incident":"<proposal.incident>",
 "episode":"<proposal.episode>","proposal_id":"<proposal.proposal_id>"}
```
永続化した後だけ `authorized_attempts[]` に返った最新attemptを
一回送信できます。proposal_idは事象・episode・正規根拠の意味上のIDで、同一の
内容ならpoll時刻が変わっても同じです。実送信のdelivery_idはclaim時に永続的に
増加するgenerationから払い出され、同じproposalでも別の試行や再通知では別IDです。古い提案、確認不能な提案、二重claimは拒否します。
claim以降はinflightとして保存し、新規・更新・解決提案も当該事象について
抑制します。CLI応答消失や実配信結果が曖昧な場合は再送せず、正規ホスト
メッセージ履歴とdelivery_id照合を先に行ってください。
```jsonc
{"kind":"delivery_unknown","incident":"<attempt.incident>",
 "episode":"<attempt.episode>","delivery_id":"<attempt.delivery_id>"}
```
確定配信だけfeedbackに記録（receiptは実配送確認ID）：
```jsonc
{"kind":"delivered","incident":"<attempt.incident>",
 "episode":"<attempt.episode>","delivery_id":"<attempt.delivery_id>",
 "receipt":"<confirmed delivery receipt>"}
```
実際に未配信と確認した場合のみ `kind:"not_delivered"` と真正確認receipt。
それ以外はinflightを解放しないこと。状態更新や観測途絶だけでは解放しません。
確定未配信を確認した後は同じsemantic proposalを再claimできますが、別generationと
別delivery_idを払い出します。未ACK reminderも送信試行ごとに新IDを払い出します。
旧attemptのreceipt履歴は消さず、同一attempt・同一結果・同一receiptの再掲だけ
冪等に受理します。旧receiptを現在のinflightに適用しないこと。
ユーザーが確認した場合：
```jsonc
{"kind":"ack","incident":"<proposal.incident>",
 "episode":"<proposal.episode>","delivery_id":"<delivered delivery_id>"}
```
ackは確認済みであり、承認・状態変更・解決ではありません。未ackの継続事象
だけ所定間隔で再提案、重大度上昇/期限変更/明示の人間判断内容変更はack後でも
再提案。配信済み事象が最新真正観測で解決した場合は終了提案。欠損/古い観測中
は未確認にして送信抑制。再発は新episode。実メッセージと状態ファイルは
分散トランザクションではありません。claim出力が消失した場合も送信結果が
確定するまで再claimしない（既存inflightを照合）。本体で外部送信は一切しません。

V3状態は旧V1/V2と異なります。旧ファイルを無断上書き・初期化しません。
既存配信の有無が曖昧ならホストで照合してから新しい専用stateを準備します。
通知可否の判定・host receipt検証は実装済み。各環境での実証拠取得・ホスト会話への
配信・確認、継続起動は接続と導入試験が必要です。未接続状態を「通知成功」と
表示しないこと。
