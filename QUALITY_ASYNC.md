# 品質撮影を状態書込から分離する（任意設定）

品質ゲートを緩和せず最大1レビュー枠の中で撮影を先に永続受付し、
Blenderの撮影プロセスだけを別実行する。研究・重複確認・他編集のstate書込を
複数条件の撮影で止めない。候補のstage_component（差分適用、GitHub候補ref等）は
従来のwriter内に残る。ここにも時間がかかる場合は別途測定が必要。

## 導入・実行
* quality_v1 が有効であり、信頼済みローカルcontroller・private model/evidence
  store・実稼働rendererを使用する環境に限る。configに任意で
  "quality_async_v1": true を追加する。モデル、参照、撮影設定、品質gateの
  policy hash、project identityは変更しない。無効/省略時は同期動作のまま。
* デプロイ時は新旧writerが混在しないよう停止・再開を明示的に行う。
  既存走行中の同期reviewは変更せず完了させる。未接続の実環境で動作を断言しない。
* 旧CASのclaimはstage済み候補と更新時点の基準を保存し、assigned
  quality_pending:true、quality_render:true、launch:falseを返す。
  review枠と既存の編集予約は維持される。reviewerを起動してはいけない。
* その確定job IDだけを信頼されたレンダー用プロセスへ渡す。state writerではなく、
  同一privateモデルストアに接続した別プロセスに以下を実行させる。

      printf '%s' '{"job":"<confirmed-job-id>"}' | python -m studio.dispatch quality-render --live --config CONFIG

  --live は正規private owner認証検証に必要。GitHubの書込は行わない。
  既存の真正rendererで全condition・両モデルを撮影し、quality.check通過済み
  JSONを review-evidence/<job>/completed-receipt.json にatomic no-clobber保存。
  成功時captured:true、launch:false。
* 状態writerは他ロールのtick、start、finishを続行する。撮影完了後、同じjobを指定：

      printf '%s' '{"job":"<confirmed-job-id>"}' | python -m studio.dispatch quality-ready --live --config CONFIG

  入力にreceipt、画像、ファイルpathを付けることは禁止。現行state/issue/基準/候補、
  renderer files、画像SHA、全condition、camera/light/render/world guard、真正receipt
  を検証後、通常のCASとowner Issue commentを永続確定して初めてlaunch:true。
  そこから従来のreview start、independent判断、finish passを行う。
  start前のquality check、finishの正規receipt SHA必須、他のrelease/排他規則はそのまま。
* launcher/component_host.py はこの二段階を自動処理する。captureは採用前の
  rendererプロセスで、LLM reviewer実稼働数には含めない。queue・monitor・viewerは
  quality_pendingを通常の割当未開始とは区別する。長期滞留 threshold
  quality_capture_s（既定1800秒）は切り分けの警告。実rendererの稼働状況は
  processログ等から確認する必要がある。

## 失敗・再開始
* capture終了が確認できず部分ディレクトリのみの場合、キャッシュのように流用したり
  receiptを自作したりしない。完了receiptがあれば通常のquality-ready検証。
* 失敗captureを続行するには、オペレーターが旧プロセス終了を確認して
  resume（job/seq/capture_stopped:true）を行う。新job ID、新撮影を要求する。
  旧jobのreceiptは新jobのものとして受理されない。releaseもcapture_stopped:trueが必要。
  自動release/上書き/予約削除は行わない。CASやcommentが不確定ならqueueを確認し
  既存修復手順を使う。
* quality-renderの終了時に別のstate書込みが起きていても問題ない。他ロールの進捗を
  invalidateしない。quality-ready時に現在のjob・basis/candidate・source・blockedを
  再検証する。古くなったjob/基準/改変画像/欠落receiptは拒否。
* private evidence directoryは信頼されたcontroller専用。Worker/LLMの任意書込みを
  許可する環境で有効化してはならない。同一OS UIDの悪意ある任意コードを暗号で
  隔離する仕組みではない。公開/worker artifact を品質receiptの代わりに使わない。
* state writerに長時間のcapture処理を戻さず、quality-readyのCAS/remote操作は
  従来通り一つずつ行う。local GitHub認証、rendererアクセス、spool運用まで接続試験する。

## 基準画像再利用（今回未実装）
ここまでの修正では設定対象の全条件を両モデルについて真正撮影する。基準再利用は別の最適化である。
同一immutableモデルを別jobやcandidate/basisラベルで撮影した場合でも、
キャッシュ可能性はadapterや撮影条件に依存する。画素と各guardが一致しても、
ファイルの撮影日時・処理時間等のmetadataによりPNG SHAが異なる場合がある。
request/ack SHAも元jobとlabelに結び付く。画像ファイルを新jobの真正撮影結果と
して登録せず、元の真正証拠を参照する契約が必要である。

正当な再利用の条件：
1. 採用済み（独立pass+現在基準と一致）の元candidate receiptからのみ候補を取得。
   元job/condition/モデルpointer/PNG SHA/真正execution ackを保持。未承認worker preview不可。
2. renderer/pin済み依存ファイル・条件・参照・モデル・kit manifest（rig/poses/shape/UV等）
   のhash完全一致。adapterごとにlabel/job/basis/candidate依存性がないことを検証し
   reuse契約を明示。全条件ごとの証明が必要。
3. 次基準用に現時点でcamera/light/render/world guardを安価な検査で再計算し、
   保存した元capture guardと比較。次candidateの新撮影guardとも完全一致。
4. copiesは元PNG SHAを保持し、現在job内の正規パスに安全に配置し、receipt上では
   trusted-reused-v1 等の明示的な由来を記録。現在job/labelの新render ackを
   捏造しない。quality.checkは元の真正captureと派生証明の両方を厳格に検証。
5. いずれか不明、policy/kit/model/基準の変更、元receipt欠落、再base等なら再撮影。
   導入時は設定された全視点・照明条件で実証し、一部条件の不一致だけでも該当条件を再撮影。

再利用を実装していない現overlayではコスト削減はstate writerの占有時間が主。
撮影総枚数の削減や壁時間の実測は未展開であり、本番改善を断言しない。
