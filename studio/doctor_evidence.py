"""Operational evidence verifier. Read-only, no provider launch or credentials.

The authenticated remote proves durable job transitions. A separately authorized
trusted runtime observer proves actor observation; neither alone proves operation.
The observer/operator trust boundary is explicit; there is no signature or
provider-auth verification merely from a JSON self-report.
"""
import base64
import re
from datetime import datetime, UTC
from pathlib import Path
from html import escape
from .api import data,sha,digest,need,unique
from .issue_store import read_records,FILE
from .monitor import runtime_view,thresholds

def time(value):
    v=datetime.fromisoformat(value)
    need(v.tzinfo is not None,"TIMESTAMP")
    return v

def current(value,now,max_age):
    try:return 0 <= (now-time(value)).total_seconds() <= max_age
    except (TypeError,ValueError):return False

def hexstr(v,n):
    return isinstance(v,str) and re.fullmatch("[a-f0-9]{"+str(n)+"}",v) is not None

def role_sources(project,roles):
    """Command schema or external actor binding; not proof of execution."""
    import shutil
    need(isinstance(roles,dict) and set(roles)==set(project.roles),"ROLE_SCHEMA")
    sources={}
    for role,v in roles.items():
        if isinstance(v,list):
            need(v and all(isinstance(x,str) and x and "\x00" not in x for x in v) and shutil.which(v[0]),"ROLE_EXECUTABLE")
            sources[role]="trusted-host"
        else:
            need(type(v) is dict and set(v)=={"kind","adapter_id","source"} and v["kind"]=="external_actor"
                 and isinstance(v["adapter_id"],str) and 0<len(v["adapter_id"])<=125 and v["source"] in ("dot-runtime","trusted-host"),"ROLE_BINDING")
            sources[role]=v["source"]
    return sources

def rows_for(board,issues,p):
    rows,missing=read_records(board,issues,p)
    need(missing is None,"UNCONFIRMED_RECEIPT")
    return list(rows.values())+list(board.get("inspection_events",{}).values())

def find_row(rows,job):
    same=[r for r in rows if r.get("job")==job]
    need(len(same)==1,"JOB_RECEIPT")
    return same[0]

def success(row):
    role=row["role"]
    state=row.get("state")
    if role=="inspection": return state in ("publishing","complete")
    return row.get("event")=="finish" and state in {
        "screen":("screened","duplicate"),
        "research":("ready",),
        "worker":("review_wait",),
        "review":("reviewed",),
    }.get(role,())

def observer(project,envelope,at,now,max_age):
    need(isinstance(envelope,dict) and envelope.get("project")==project.identity
         and current(envelope.get("observed_at"),now,max_age)
         and time(envelope["observed_at"])==time(at),"RUNTIME_PROVENANCE")
    # Check schema and freshness at its own timestamp, rather than converting an
    # archived observation to a new heartbeat. Do not require complete coverage
    # to prove one actor actually appeared in a trusted inventory.
    v=runtime_view(project,envelope,time(at),thresholds({}))
    need(v.get("quality") in ("confirmed","partial"),"RUNTIME_SCHEMA")
    return v

def verify_roles(project,roles,bundle,store,snapshot,runtime,*,trusted=False,max_age=3600,now=None):
    """Verify provider role evidence against exact authenticated state history."""
    import json
    now=now or datetime.now(UTC)
    results={k:"unknown" for k in project.roles}
    if not trusted or not bundle or not snapshot:return results
    try:
        sources=role_sources(project,roles)
        ref,board,issues=snapshot
        need(hexstr(ref,40) and board.get("project")==project.identity,"LIVE_SNAPSHOT")
        need(type(bundle) is dict and set(bundle)=={"version","project","repository","roles_sha256","receipts"}
             and bundle["version"]==1 and bundle["project"]==project.identity and bundle["repository"]==project.repository
             and bundle["roles_sha256"]==sha(data(roles)) and type(bundle["receipts"]) is list
             and len(bundle["receipts"])<=len(project.roles),"ROLE_ENVELOPE")
        live_rows=rows_for(board,issues,project)
        # Permit the current basis and its latest directly promoted previous
        # basis, not an arbitrary old ancestor or unrelated baseline.
        approved=[r for r in live_rows if r.get("role")=="review" and r.get("state")=="reviewed"
                  and r.get("candidate")==board["basis"] and r.get("verdict")=="pass"]
        previous=max(approved,key=lambda r:r["seq"])["basis"] if approved else None
        permitted=[board["basis"]]+([previous] if previous else [])
        cached={ref:(board,live_rows)}
        def historical(h):
            need(hexstr(h,40),"STATE_REF")
            if h not in cached:
                comp=store.api("compare/"+h+"..."+ref+"?per_page=1")
                need(comp.get("status")=="ahead" and comp.get("merge_base_commit",{}).get("sha")==h,"STATE_ANCESTRY")
                blob=store.api(f"contents/{FILE}?ref={h}")
                old=json.loads(base64.b64decode(blob["content"]),object_pairs_hook=unique)
                need(old.get("project")==project.identity and type(old.get("seq")) is int and old["seq"]<=board["seq"],"STATE_PROJECT")
                cached[h]=(old,rows_for(old,issues,project))
            return cached[h]
        seen=set()
        for proof in bundle["receipts"]:
            role=proof.get("role") if isinstance(proof,dict) else None
            if role not in results:continue
            if role in seen:results[role]="unknown";continue
            seen.add(role)
            try:
                keys={"role","job","actor","basis","source","receipt_ref","receipt_sha256","observed_at","runtime"}
                need(set(proof) in (keys,keys|{"finish_ref","finish_sha256"}),"ROLE_RECEIPT_FIELDS")
                need(proof["source"]==sources[role] and proof["basis"] in permitted and current(proof["observed_at"],now,max_age),"ROLE_PROVENANCE")
                old,rows=historical(proof["receipt_ref"])
                row=find_row(rows,proof["job"])
                need(row.get("role")==role and row.get("thread")==proof["actor"] and row.get("basis")==proof["basis"]
                     and row.get("state")=="running" and sha(data(row))==proof["receipt_sha256"],"ROLE_START_RECEIPT")
                need(time(row["at"])<=time(proof["observed_at"]),"ROLE_TIME")
                v=observer(project,proof["runtime"],proof["observed_at"],now,max_age)
                a=v["records"].get(proof["job"])
                need(a and a["thread"]==proof["actor"] and a["role"]==role and a["state"] in ("running","succeeded"),"ACTOR_OBSERVATION")
                if "finish_ref" in proof:
                    finboard,finrows=historical(proof["finish_ref"])
                    relation=store.api("compare/"+proof["receipt_ref"]+"..."+proof["finish_ref"]+"?per_page=1")
                    need(relation.get("status")=="ahead" and relation.get("merge_base_commit",{}).get("sha")==proof["receipt_ref"],"FINISH_ANCESTRY")
                    fin=find_row(finrows,proof["job"])
                    need(finboard["seq"]>old["seq"] and fin.get("role")==role and fin.get("thread")==proof["actor"]
                         and fin.get("basis")==proof["basis"] and sha(data(fin))==proof["finish_sha256"] and success(fin)
                         and now>=time(fin["at"])>=time(proof["observed_at"]),"ROLE_FINISH_RECEIPT")
                else:
                    # A running proof must still match current actual observation
                    # and current durable actor; a stale observer is never green.
                    live=find_row(live_rows,proof["job"])
                    u=runtime_view(project,runtime,now,thresholds({}))
                    act=u.get("records",{}).get(proof["job"])
                    need(a["state"]=="running" and live.get("state")=="running" and live.get("thread")==proof["actor"]
                         and live.get("role")==role and live.get("basis")==proof["basis"] and act
                         and act["role"]==role and act["thread"]==proof["actor"] and act["state"]=="running","LIVE_ACTOR")
                results[role]="verified"
            except Exception:results[role]="unknown"
        # Snapshot must remain current throughout verification.
        final_ref,final_board=store.board()
        need(final_ref==ref and final_board==board,"STATE_CHANGED")
    except Exception:return {k:"unknown" for k in project.roles}
    return results

def verify_monitor(project,report,runtime,snapshot,now=None):
    now=now or datetime.now(UTC)
    if not snapshot or not isinstance(report,dict):return False
    ref,board,_=snapshot;m=report.get("metrics") or {}
    v=runtime_view(project,runtime,now,thresholds({}))
    return bool(report.get("read_only") is True and current(report.get("at"),now,120)
                and m.get("project")==project.identity and m.get("repository")==project.repository
                and m.get("snapshot_status")=="verified" and m.get("seq")==board["seq"] and m.get("ref")==ref
                and m.get("basis")==board["basis"] and v.get("quality")=="confirmed"
                and m.get("actual_running")==v.get("actual_running")
                and m.get("execution_quality")=="confirmed" and m.get("execution_mode")==v.get("mode")
                and not any(f.get("severity")=="error" for f in report.get("findings",[]) if isinstance(f,dict)))

def verify_viewer(project,evidence,snapshot,*,trusted=False,now=None):
    """Verify content-bound, explicitly trusted private open observation.

    This cannot independently know whether a human really viewed a screen.
    The caller must provide genuine authorized access evidence, not worker data.
    """
    now=now or datetime.now(UTC)
    if not trusted or not snapshot or not isinstance(evidence,dict):return False
    try:
        ref,board,_=snapshot
        need(set(evidence)=={"project","repository","basis","queue_seq","state_ref","generated_at","opened_at","source","access","read_only","report_path","html_sha256"},"VIEWER_FIELDS")
        need(evidence["project"]==project.identity and evidence["repository"]==project.repository and evidence["basis"]==board["basis"]
             and evidence["queue_seq"]==board["seq"] and evidence["state_ref"]==ref and evidence["source"]=="trusted-private-viewer-open"
             and evidence["access"]=="private" and evidence["read_only"] is True and current(evidence["opened_at"],now,3600)
             and current(evidence["generated_at"],now,3600) and time(evidence["generated_at"])<=time(evidence["opened_at"]),"VIEWER_PROVENANCE")
        p=Path(evidence["report_path"]);root=Path(project.model["root"]).resolve()
        need(p.is_absolute() and p.resolve()==p and p.is_relative_to(root) and p.is_file()
             and p.suffix.lower()==".html" and p.stat().st_mode&0o077==0 and p.stat().st_size<=64_000_000
             and hexstr(evidence["html_sha256"],64) and digest(p)==evidence["html_sha256"],"VIEWER_FILE")
        s=p.read_text()
        need("seq "+str(board["seq"])+"</p>" in s and escape(board["basis"]["commit"]) in s
             and escape(board["basis"]["model_sha256"]) in s,"VIEWER_CONTENT")
        return True
    except Exception:return False
