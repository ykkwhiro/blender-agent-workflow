# Serial Work 手順

## 2ファイル設定（固定版 2216f1ad への追加）

新形式は [project.json](templates/project.json) と [launch-map.json](templates/launch-map.json) の組で使用する。
実行時に --config に渡すのは launch-map.json。従来の --config と workflow_policy.json の組も引き続き使用できる。

| ファイル | 設定 |
|---|---|
| project.json | config に作品、モデル、部位と資源、検査条件、接続先。policy に元指示、許可範囲、操作種別、Astra対象。 |
| launch-map.json | project_file はこのファイルからの相対パスまたは絶対パス。model_root と workspace は絶対パス。actors は担当IDから役割への対応。project_identity は変換時に計算した照合値。 |

### 既存設定からの書き出し（オフライン）

    python3 -B -m workflow.settings --config /private/workflow-config.json --workspace /private/jobs --out /private/new-settings
    python3 -B -m workflow.settings --check /private/new-settings/launch-map.json

モデルルートの workflow_policy.json を読み、作品識別値の一致を検証する。
出力先には未作成のディレクトリを指定する。元ファイル、モデル、project_current.json、チケットは変更しない。
旧 studio の project.json や外部ランチャー固有の launch-map.json は変換対象外。
従来の config に含まれる旧起動用の拡張キーは互換性のため保持する。直列版の担当照合には actors を使う。
外部の起動設定にモデル指定がある場合、必要に応じて launch-map.json の llms に担当IDとモデル名の辞書を指定する。
実際のモデル選択とコンテキスト継承の制御は起動元で行う。

--check は設定形式と識別値を照合する。実ファイルや外部接続の稼働確認は行わない。
サンプルは架空の値を使用している。config の識別対象を変えると project_identity が変わる。
新規作品の識別値は以下で確認できる。既存作品の不一致は設定と現行ポインタを調査し、値を安易に書き換えない。

    python3 -B -c 'from workflow.project import Project; from studio.api import jsonfile; c=jsonfile("project.json")["config"]; c["model"]["root"]=jsonfile("launch-map.json")["model_root"]; print(Project(c).identity)'

### 起動元との接続

信頼する起動元から --actor を渡す。actors から工程を決め、inspection は issue に対応する。
--workspace と --stage を明示する場合は設定との一致が必要。
llms に登録した担当には実際に選択した --launch-model が必要。Astra制約と再編集の検証は従来どおり。
以下は本番書き込みを伴う起動例。設定確認には上の --check を使用する。

    python3 -B -m workflow --live --config /private/new-settings/launch-map.json --actor a --once

### テスト

    PYTHONPATH=tests:. python3 -B -m unittest -v test_settings test_preview test_serial

## 従来の手順

以下のコマンド例の project.json は従来の単独configの例。2ファイル版の project.json と区別する。

Linux、Python 3.11 以降、requirements.txt の依存ライブラリ、Blender、実接続時のみ認証済み gh が必要。プロジェクト側で使用するコミットを固定し、リポジトリ直下で実行する。旧入口との同時稼働は禁止。

    python3 -B -m workflow --help
    PYTHONPATH=tests:. python3 -B -m unittest -v test_preview test_serial

テストは模擬 GitHub と実際の Blender を使用する。設定・モデル・認証情報はこのリポジトリの外に置く。

## 切替前

1. 旧入口を停止し実行中の作業、未確定の書き込み、未採用の候補を解消する。元のコード、設定、モデル、project_current.json、Issue・ラベル・コメントのエクスポートと旧版の Git ref を保存。既存プロジェクトでは従来の設定ファイルを維持する。templates/serial.json は新規用の例。
2. オフラインで以下を実行。issues.json は番号文字列をキーにした GitHub REST Issue の辞書で、各値に全コメントの配列 notes と件数 comments が必要。移行済みなら --board と --defer は不要。モデルの root はコピー先の絶対パスにしてよい。

        python3 -m workflow.preview --config project.json --issues issues.json --board board.json --defer 12 > preview.json

   既存の workflow ラベルが揃っていれば changes は空。部分移行は停止。初回のみ旧 board v4 から差分を作る。内容と元スナップショットの一致を確認した担当者が別途、指定コメントだけを追記し ID を控え、ラベルを反映し、未作成の project_current.json を出力の project_current で初期化する。本文・既存コメント・開閉状態・モデルはそのまま。再度プレビューし、現行ポインタのファイル SHA256 と Git ref を照合する。切替前に戻す場合は before のラベルと旧ポインタを復元し、追加分は記録した ID だけを対象にする。稼働後の変更を過去の一括エクスポートで巻き戻さない。
3. workflow/transition.py の STAGES に workflow: を付けたラベル、priority:high・medium・low の各ラベルと kind:inspection を事前に用意。各チケットには工程と優先度各1個が必要。別方針のチケットは deferred のままにする。モデル root の workflow_policy.json に project_current と同じ project、元指示、登録済みの担当、許可範囲を設定する。以下は例。

        {"project":"<project hash>","instructions":"元指示","actors":{"i":"inspection","a":"research","b":"plan","c":"edit","d":"review"},"scopes":["mat"],"operation_types":["material"],"astra_only":["17"]}

## 起動済み Work からの呼び出し

信頼する起動元が担当、工程、編集時の実際のモデル選択を渡す。認証済みの単一書き手と同じモデル root を使う。Work の自己申告で担当やモデルを決めない。登録・役割の分離は起動側の責任。--live は実書き込み。

    python3 -m workflow --live --config project.json --workspace /absolute/private/jobs --actor a --stage research --once

作業ディレクトリは事前作成。stage は issue（検査・保留見直し）、research、plan、edit、review。Astra 限定チケットと再編集時は edit に --launch-model gpt-6.3-astra が必要。--once を外すと同じ担当で続行。handoff は指定役割へ渡す。busy、unavailable、model_mismatch、通信エラーは空扱いしない。GitHub への書き込み成否が不明なら対象チケット、ref、ポインタを照合してから再開する。

ticket の folder 内の prompt.txt と context.json を読み、指定された1件のチケットだけを扱う。自然文は冒頭の1行を <!-- work-note --> として担当 Work が投稿する。指示変更はこの印を付けない。機械コメントと工程遷移は Python が記録。標準入力へ1行で返す。

    {"job":"<job>","context_sha256":"<context_sha256>","answer":{"verdict":"studied","reference":"資料","reason":"根拠"}}

各役割の返答は roles/ と tests/test_serial.py を参照。編集は指定コピーで行い、終了確認 editing_stopped を true にする。中断時は同じ引数と --resume チケット番号:job で元の操作を再開。未指定モデルも維持する。別担当の局所・周辺・全体・指示・範囲の合格と技術検証後に現行ポインタを置換する。旧モデルは残る。範囲外は held で相談。再編集は1回。

通常処理が尽きたら reconsider に対して理由を当該チケットに投稿し、issue（文字列）、model_sha256、resume（真偽）を1行の JSON で返す。再開可能なら research-ready。create_inspection は Work が出力どおりのタイトル・本文・ラベルで1件のチケットだけ作り再実行する。投稿結果が不明なら先に照合。発見事項は Work が research-ready と優先度付きで発行。idle は当該モデルの検査完了。検査の保留は inspection_blocked。採用直後の追加検査チケットは作らない。

モデル指定が合わない編集チケットは選択時に飛ばし、適格なチケット間で工程・優先度・作成順を守る。対象外だけが残る場合は model_mismatch で起動元に返す。再開は元の担当とモデル指定に固定する。

見直し済みの保留チケット番号は同じ Workflow インスタンス内の直前の走査分だけ記憶する。同一モデルで保留が続く間は機械記録の再読を省く。モデル変更時やプロセス再起動時は GitHub から読み直す。CLI は idle で終了するため、別プロセス間のキャッシュはない。

## 保存姿勢による比較撮影

既存の quality_v1 に接続する任意の[撮影アダプター](POSE_CAPTURE.md)。
基準の再撮影、候補用の姿勢データ生成、参照・基準・候補の横並び比較に対応する。
従来のシーン指定や外部アダプターは引き続き利用できる。
