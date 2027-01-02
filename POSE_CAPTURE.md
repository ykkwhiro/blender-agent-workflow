# 保存姿勢による顔モデルの比較撮影

撮影用 Python は adapters/pose_capture で管理する。作品の blend、本人画像、カメラ、
姿勢配列、設定、撮影結果はリポジトリ外の非公開領域に置く。旧キットの Python は
コピーも実行もしない。Blender 4.3.2 で検証。既存の登録済み撮影キットが必要。

## オフラインで確認する

既存の信頼済み設定と、対応する基準版のキットディレクトリを指定する。
profile は templates/pose-profile.json の項目を作品に合わせて用意する。
この例の名前・数値は架空。元キットの姿勢・光源・対象と一致する値を使う。

~~~sh
umask 077
python3 -B -m workflow.pose_kit prepare "$CONFIG" "$SOURCE_KIT" "$PROFILE" "$NEW_DIR"
python3 -B -m workflow.pose_kit baseline "$NEW_DIR/config.json" baseline01
~~~

NEW_DIR は未使用の絶対パス。参照、登録情報、モデルを照合し、データだけの
kits/<commit>、読み取り専用モデルを含む store、撮影用 config.json を新規作成する。
途中失敗したディレクトリは再利用しない。baseline は store/review-evidence/<job>
に各条件の PNG と記録を出力する。既存ジョブへの上書きは不可。
旧画像との再現性は画素と capture の両方で比較する。PNG の日時や処理時間は毎回異なる。
各画像の保存後の改変検出にはファイル自体の SHA256 を使う。

## 対応データ

- quality_v1.conditions に adapter_input の view（英数字、ハイフン、下線）と lamp
  （posed は保存照明、rake は側方光）が必要。同じ view では同じ参照を使う。
- source の registry.json が basis.json と全ファイルを照合する。各視点の
  ref-<view>.png、<view>-posed.npy、rig.json、groups.npz が必要。
  rig は camera、posed、rake と共通の guards、順序を維持した shape_keys を持つ。
- mesh はメッシュ名。attachments は撮影時に外すオブジェクトとモディファイア名の組。
  follow は姿勢に追従するカーブオブジェクトの名前の先頭部分。curves と prefixes で
  保護する毛データを指定し、moving のみ移動を許す。resource_count は tint を含む件数。
- groups は皮膚・眼球外側・内側の順。trace_x、trace_y はミリ単位の開始・終了・間隔、
  trace_z はレイの開始位置。margin は再構成する湿潤縁材質とオブジェクトの接頭辞。
  左右対称の探索域、三角形メッシュ、保存姿勢に対応する顔モデルが対象。
  side_light は側方光の配置と強度。width は保存カメラの幅。rig の校正時は16サンプル、
  実レンダーには各条件の samples と percentage を適用する。
- 頂点と全キーの変位が共通の場合に限り、その差を各保存姿勢に転写する。
  トポロジー変更、独立キーの変形、撮影で置き換える材質やモディファイアの変更は拒否する。
  この場合は姿勢の再評価または別の撮影方法が必要。動的安全性の証明には使わない。

## ワークフローとの接続

prepare の設定は隔離試験専用。既存の quality.trusted_render と quality.capture が
quality_v1.adapter を呼び出す。公開用コードに作品名、絶対パス、参照画像を埋め込まない。
導入時は専用設定の argv、files、参照パスを移行先に合わせて固定する。
これらはプロジェクト識別値の計算対象。稼働中の設定を直接置換しない。
旧設定を保全し、現行ポインタ・担当ポリシーとの整合を移行時に別途確認する。

既存 quality.capture の戻り値を JSON に保存した場合は次のコマンドで検証し、比較する。
出力先は未作成のディレクトリ。全画像を同じ矩形で切り出す場合は --crop X Y W H を追加する。
画像サイズが異なるときは拡縮せず停止する。列順は参照、基準、候補。採用判断は行わない。

~~~sh
python3 -B -m workflow.pose_compare "$CONFIG" "$RECEIPT" "$NEW_PANELS"
PYTHONPATH=tests:. python3 -B -m unittest test_pose_kit test_preview test_serial
~~~
