"""Render a private, static, mobile-readable review snapshot. No network or state writes."""
import argparse
import json
import base64
import hashlib
import os
from datetime import datetime, UTC
from html import escape
from pathlib import Path
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

def h(v):
    return escape(str(v if v is not None else "不明"),quote=True)

def table(rows,cols):
    return "<div class='scroll'><table><thead><tr>"+''.join("<th>"+h(label)+"</th>" for _,label in cols)+"</tr></thead><tbody>"+''.join("<tr>"+''.join("<td>"+h(row.get(k))+"</td>" for k,_ in cols)+"</tr>" for row in rows)+"</tbody></table></div>" if rows else "<p>表示可能な記録なし</p>"

def render(queue,monitor=None,evidence=None,generated_at=None,project=None,runtime=None,image_root=None,timezone=None):
    if not isinstance(queue,dict): raise ValueError("queue report required")
    monitor=monitor or {}; metrics=monitor.get("metrics") or {}
    now=generated_at or datetime.now(UTC).isoformat()
    tz_name=timezone or (project.cfg.get("viewer_timezone") if project else None) or "UTC"
    try:tz=ZoneInfo(tz_name)
    except (TypeError,ZoneInfoNotFoundError):raise ValueError("Invalid viewer timezone") from None
    def local(value):
        try:
            t=datetime.fromisoformat(value)
            if t.tzinfo is None:return None
            return t.astimezone(tz).strftime("%Y-%m-%d %H:%M:%S %Z (%z)")
        except (TypeError,ValueError):return None
    def pointer_text(p):
        if not isinstance(p,dict):return "基準未照合"
        return "commit "+str(p.get("commit","不明"))+" / SHA-256 "+str(p.get("model_sha256","不明"))

    records=queue.get("records") or {}
    tickets={str(k):{"issue":str(k),**v} for k,v in records.items()}
    for row in queue.get("queue") or []:
        n=str(row["issue"]); tickets.setdefault(n,{"issue":n,"state":"待機"}).update({k:v for k,v in row.items() if k not in ("state",)})
    for n,reason in (queue.get("blocked") or {}).items():
        tickets.setdefault(n,{"issue":n,"state":"保留"}).update(blocked=reason)
    jobs=queue.get("active_jobs") or []
    for row in jobs:
        n=str(row["issue"]); tickets.setdefault(n,{"issue":n}).update(state=row.get("state"),job=row.get("job"),role=row.get("role"))
    ticket_rows=[v for v in tickets.values() if not v.get("issue","").startswith("inspection:")]
    basis=queue.get("basis") or {}
    from studio.doctor import fresh
    match=bool(project and queue.get("repo")==project.repository and metrics.get("repository")==project.repository and metrics.get("project")==project.identity and metrics.get("seq")==queue.get("seq") and metrics.get("basis")==queue.get("basis") and fresh(monitor.get("at")) and metrics.get("snapshot_status")=="verified")
    actual=metrics.get("actual_running") if match else None
    actors=[]
    if match and isinstance(runtime,dict) and runtime.get("project")==project.identity and runtime.get("coverage")=="complete" and fresh(runtime.get("observed_at")):
        actors=[x for x in runtime.get("actors",[]) if isinstance(x,dict)]
    def image(v):
        # Local-only explicit PNG fixture, content-addressable and bounded.
        if not image_root or not isinstance(v,dict) or not isinstance(v.get("file"),str): return h(v)
        path=Path(v["file"]); root=Path(image_root).resolve()
        if path.is_absolute() or ".." in path.parts:return "画像パス不正"
        try:
            p=(root/path).resolve(strict=True)
            if not p.is_relative_to(root) or p.suffix.lower()!=".png" or p.stat().st_size>8_000_000:return "画像範囲外"
            data=p.read_bytes()
            if not data.startswith(b"\x89PNG\r\n\x1a\n") or hashlib.sha256(data).hexdigest()!=v.get("sha256"):return "画像の検証に失敗"
            return "<img loading='lazy' alt='比較画像' src='data:image/png;base64,"+base64.b64encode(data).decode()+"'>"
        except OSError:return "画像なし"
    basis_updated_at=queue.get("basis_updated_at") if project and queue.get("project")==project.identity and queue.get("repo")==project.repository else None
    def quality_comparisons():
        nonlocal basis_updated_at
        q=queue.get("quality_evidence") or {};r=q.get("receipt") or {}
        if not project or queue.get("project")!=project.identity or queue.get("repo")!=project.repository:return []
        from studio.api import data,sha
        if q.get("receipt_sha256")!=sha(data(r)):return []
        root=Path(image_root).resolve() if image_root else None
        def rel(v,hash):
            if root is None:return None
            p=Path(v).resolve()
            return {"file":str(p.relative_to(root)),"sha256":hash} if p.is_relative_to(root) else {"file":"../invalid","sha256":hash}
        state=q.get("state")
        candidate_pointer=r.get("candidate")
        previous_pointer=r.get("basis")
        candidate_current=bool(candidate_pointer and candidate_pointer==basis and state=="reviewed")
        previous_current=bool(previous_pointer and previous_pointer==basis)
        if candidate_current:
            candidate_label="現在の作業基準（独立レビュー合格）"
            basis_updated_at=basis_updated_at or q.get("at")
        elif state=="held":
            candidate_label="保留候補（未採用）"
        elif state=="reviewed":
            candidate_label="過去のレビュー合格候補（現基準ではない）"
        else:
            candidate_label="確認候補（未採用）"
        previous_label="現在の作業基準" if previous_current else "比較用基準（旧版または未照合）"
        rows=[]
        for c in r.get("conditions",[]):
            try:
                cond=c["condition"];i=c["images"]
                rows.append(dict(view=cond["name"],updated_at=q["at"],candidate=pointer_text(candidate_pointer),previous_basis=pointer_text(previous_pointer),candidate_label=candidate_label,previous_label=previous_label,result=state,
                     reference=rel(cond["reference"],cond["reference_sha256"]),latest=rel(i["candidate"]["file"],i["candidate"]["sha256"]),
                     previous=rel(i["basis"]["file"],i["basis"]["sha256"])))
            except (KeyError,TypeError,ValueError):return []
        return rows
    def comparisons(items):
        parts=[]
        for row in items:
            labels=(("reference","参照"),("latest",row.get("candidate_label","比較用候補（基準未照合）")),("previous",row.get("previous_label","比較用基準（未照合）")))
            columns=[]
            for key,label in labels:
                ptr=row.get("candidate") if key=="latest" else row.get("previous_basis") if key=="previous" else None
                columns.append("<div><b>"+h(label)+"</b><br>"+image(row.get(key))+("<small>"+h(ptr)+"</small>" if ptr else "")+"</div>")
            parts.append("<section><h3>"+h(row.get("view"))+"</h3><p>比較画像更新: "+h(local(row.get("updated_at")))+"</p><div class='compare'>"+"".join(columns)+"</div><p>判定: "+h(row.get("result"))+"</p></section>")
        return "".join(parts)
    quality_rows=quality_comparisons()
    # Operator-provided images cannot override verified quality-receipt labels.
    # They remain explicitly unverified supplemental images.
    manual_rows=[{k:v for k,v in row.items() if k not in ("candidate_label","previous_label")} for row in (evidence or {}).get("comparisons",[]) if isinstance(row,dict)]
    if basis_updated_at is None and isinstance(evidence,dict) and evidence.get("basis")==basis and basis:
        basis_updated_at=evidence.get("basis_updated_at")
    jobs=[dict(row,at=local(row.get("at")),state="品質撮影・検証待ち（レビュアー未起動）" if row.get("quality_pending") else row.get("state")) for row in jobs]

    # Queue running is not actual execution. No direct, verified inventory = unknown.
    if not isinstance(actual,(int,dict,list)): actual=None
    sections=[
      "<h1>制作レビュー</h1><p class='note'>読み取り専用。コメントの登録・承認・チケット編集は接続されていません。作品データは公開しないでください。</p>",
      "<p>表示生成: "+h(local(now))+"</p><p>キュー状態: "+h(queue.get("status"))+" / seq "+h(queue.get("seq"))+"</p>",
      "<h2>作業基準</h2><p>commit: "+h(basis.get("commit"))+"<br>model SHA-256: "+h(basis.get("model_sha256"))+"<br>最終モデル更新: "+h(local(basis_updated_at))+"</p>",
      "<h2>実稼働</h2><p>監視による実稼働数: "+h(actual)+"。永続キューの実行中表示とは区別します。</p>",
      "<h3>観測されたactor</h3>"+table(actors,[("job","job"),("thread","actor"),("role","役割"),("state","実状態"),("heartbeat_at","heartbeat")]),
      "<h2>割当・編集予約</h2>"+table(jobs,[("issue","チケット"),("role","役割"),("state","キュー上の状態"),("thread","actor"),("scope","予約範囲"),("at","更新時刻"),("blocked","阻害")]),
      "<h2>チケット</h2>"+table(ticket_rows,[("issue","番号"),("title","題名"),("state","状態"),("priority","優先度"),("role","役割"),("blocked","阻害"),("reason","理由"),("verdict","レビュー")]),
      "<h2>監視診断</h2>"+table((monitor.get("findings") or []) if match else [],[("severity","重要度"),("code","種類"),("subject","対象"),("evidence","根拠"),("recommended_action","対応")]),
      "<h2>参照・比較・根拠</h2>"+comparisons(quality_rows)+("<h3>追加比較資料（基準未照合）</h3>"+comparisons(manual_rows) if manual_rows else "")
    ]
    return """<!doctype html><html lang="ja"><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1"><meta http-equiv="Content-Security-Policy" content="default-src 'none'; style-src 'unsafe-inline'; img-src data:"><title>制作レビュー</title><style>body{font:16px system-ui,sans-serif;background:#f5f7f8;color:#162b34;max-width:1000px;margin:auto;padding:16px}h2{margin-top:28px}.note{background:#fff4ce;padding:12px}.scroll{overflow:auto}table{border-collapse:collapse;background:white;width:100%;font-size:14px}td,th{padding:8px;border-bottom:1px solid #ddd;text-align:left;min-width:85px;overflow-wrap:anywhere}th{background:#dce8e9}p{overflow-wrap:anywhere}.compare{display:grid;grid-template-columns:repeat(3,minmax(0,1fr));gap:6px}.compare img{width:100%;height:auto}.compare small{display:block;font-size:11px;overflow-wrap:anywhere}</style><body>"""+"".join(sections)+"</body></html>"

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--timezone",help="IANA timezone, e.g. Asia/Tokyo");p.add_argument("--config",required=True);p.add_argument("--runtime");p.add_argument("--image-root");p.add_argument("--queue",required=True);p.add_argument("--monitor");p.add_argument("--evidence");p.add_argument("--output",required=True)
    a=p.parse_args()
    def read(x):return json.loads(Path(x).read_text()) if x else None
    out=Path(a.output)
    if out.suffix.lower()!=".html":raise ValueError("HTML output required")
    from studio.project import load
    project=load(a.config);queue=read(a.queue)
    if queue.get("repo")!=project.repository:raise ValueError("Project mismatch")
    report=render(queue,read(a.monitor),read(a.evidence),project=project,runtime=read(a.runtime),image_root=a.image_root,timezone=a.timezone)
    fd=os.open(out,os.O_WRONLY|os.O_CREAT|os.O_EXCL,0o600)
    with os.fdopen(fd,"w",encoding="utf8") as f:f.write(report)

if __name__=="__main__":main()
