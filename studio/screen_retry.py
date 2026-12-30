"""Preserve authenticated canonical screening on a new investigation, not a new finding.

No caller-supplied screen proof. Existing owner receipts and exact state
first-parent history are authoritative. A retry still receives a fresh
research comparison, plan, input and working basis.
"""
import re
import subprocess
from .api import data, sha, need
from .issue_store import decode

FIELDS=("screen_actor","screen_source","screening","match","related")
SHA=re.compile(r"[a-f0-9]{64}\Z")
JOB=re.compile(r"[A-Za-z0-9_.:-]{1,125}\Z")


def subject_hash(issue,project):
    """Exact screening inputs excluding a single final explicit plan section.

    Owner notes are never guessed to be plan-only. A changed symptom,
    reference, title, preamble, or owner note requires fresh screening.
    Old receipts without this proof require the original complete source.
    """
    body=issue["body"] or ""
    headers=list(re.finditer(r"(?m)^(?:##\s*)?(問題点?|リファレンス|参照|解決方針|方針)(?:[：:]|\s*$)",body))
    plans=[m for m in headers if m.group(1) in ("解決方針","方針")]
    if len(plans)>1 or plans and plans[0]!=headers[-1]:return None
    prefix=body[:plans[0].start()].rstrip() if plans else body.rstrip()
    notes=[c["body"] for c in sorted(issue["notes"],key=lambda c:c["id"])
           if (c.get("user") or {}).get("login")==project.owner
           and not c["body"].startswith(project.record_marker)]
    return sha(data([issue["title"],prefix,notes]))


def canonical(q,n,row):
    """The same Issue remains its canonical work item; never revive duplicate."""
    if row.get("match")=="new":return row.get("related") is None
    if row.get("match")!="recurrence":return False
    target=row.get("related")
    prefix=q.project.ticket_prefix
    if not isinstance(target,str) or not target.startswith(prefix):return False
    k=target[len(prefix):]
    if not re.fullmatch(r"[1-9][0-9]*",k) or k==n or k not in q.info or k in q.outbox_hidden:return False
    other=q.rows.get(k,{})
    return other.get("state")!="duplicate" and (q.info[k]["blocked"]=="closed" or other.get("state")=="reviewed")


def ledger_bodies(q, n):
    if q.board["version"] != 4:
        return
    from .issue_store import encode
    from .ledger import receipt
    ledger = q.board["ledger"]
    for h, event in ledger["events"].items():
        if event["ticket"]["issue"] == n and event["attempt"]["seq"] > ledger["origin"]["seq"]:
            yield h, encode(receipt(q.board, h, q.project), q.project)


def confirmed_edge(q, board, n, h, body):
    if board["version"] == 3:
        return board.get("pending") == {"issue":n, "body":body}
    from .ledger import receipt
    r = receipt(board, h, q.project)
    return (r["issue"] == n and r["seq"] == board["seq"]
            and board["heads"][n] == h and board["pending"] is None)


def decision_job(row):
    return row.get("role") == "screen" or (row.get("role") == "research" and
            row.get("initial_comparison_v1") is True)


def decision_result(row):
    if row.get("event") != "finish":
        return False
    if row.get("role") == "screen":
        return row.get("state") == "screened" and (row.get("screening") or {}).get("source") == "screen"
    from .work_routes import bound
    return (decision_job(row) and bound(row.get("work_route"))
            and row.get("state") in ("ready","screened","held")
            and (row.get("screening") or {}).get("source") == "initial_research_v1"
            and row.get("thread") == row.get("screen_actor") and "candidate_sources" in row)


def same_decision_job(a, b):
    return (decision_job(a) and a.get("role") == b.get("role")
            and (a["role"] == "screen" or
                 (a.get("work_route") == b.get("work_route") and
                  a.get("candidate_sources") == b.get("candidate_sources") and
                  a["comparison_material_sha256"] == b["comparison_material_sha256"] and
                  (a.get("event") == "finish" or
                   (a["research_inputs"]["mode"] == "declared_v1" and
                    a["research_inputs"]["issue"] == b["issue"] and
                    a["research_inputs"]["comparison"] == b["comparison"])))))


def cached_valid(q,n,row,*,material=False):
    """Recheck every pinned owner receipt in the already-fetched Issue snapshot.

    The first-parent proof is established only at retry. Its exact receipts
    must still exist for every subsequent admission/continuation; a deleted
    or edited historical note cannot authorize research or editing. No
    additional history API reads are needed during queue polls.
    """
    p=row.get("screen_retry_proof")
    if p is None:return not (row.get("event")=="retry" and row.get("state")=="screened")
    try:
        need(type(p) is dict and set(p)=={"version","receipt_sha256","start_receipt_sha256",
             "assigned_receipt_sha256","screen_seq","screen_job","screen_basis","original_source",
             "screen_ref","start_ref","assigned_ref"} and p["version"]==2,"SCREEN_RETRY_CACHED_SCHEMA")
        refs=[p[k] for k in ("screen_ref","start_ref","assigned_ref")]
        need(len(set(refs))==3 and all(type(v) is int and v>=0 or isinstance(v,str) and re.fullmatch(r"[a-f0-9]{40}",v) for v in refs),"SCREEN_RETRY_CACHED_REFS")
        keys=[p[k] for k in ("receipt_sha256","start_receipt_sha256","assigned_receipt_sha256")]
        need(len(set(keys))==3 and all(isinstance(k,str) and SHA.fullmatch(k) for k in keys),"SCREEN_RETRY_CACHED_HASH")
        found={h:decode(body,q.project) for h,body in ledger_bodies(q,n) if h in keys}
        for note in q.issues[n]["notes"]:
            if (note.get("user") or {}).get("login")!=q.project.owner:continue
            body=note["body"];h=sha(body.encode())
            if h in keys:
                need(h not in found,"SCREEN_RETRY_CACHED_DUPLICATE")
                found[h]=decode(body,q.project)
        need(set(found)==set(keys),"SCREEN_RETRY_CACHED_MISSING")
        finish,start,assigned=[found[k] for k in keys]
        need(all(r.get("issue")==n and same_decision_job(r,finish) and r.get("job")==p["screen_job"]
                 and r.get("basis")==p["screen_basis"] and r.get("source")==p["original_source"]
                 for r in (finish,start,assigned))
             and decision_result(finish)
             and finish.get("seq")==p["screen_seq"] and finish.get("released") is True
             and canonical(q,n,finish) and start.get("state")=="running" and start.get("event")=="start"
             and assigned.get("state")=="assigned" and assigned.get("event") in ("claim","resume")
             and assigned.get("thread") is None and start.get("thread")==finish.get("screen_actor")
             and finish.get("thread")==finish.get("screen_actor")
             and finish.get("screen_source")==p["original_source"]
             and all(start.get(k)==finish.get(k) for k in ("base","comparison","comparison_issues"))
             and start==dict(assigned,state="running",thread=start["thread"],event="start",
                             seq=start["seq"],at=start["at"])
             and assigned["seq"]<start["seq"]<finish["seq"]
             and all(row.get(k)==finish.get(k) for k in FIELDS if k!="screen_source")
             and row.get("screen_subject_sha256")==finish.get("screen_subject_sha256"),
             "SCREEN_RETRY_CACHED_RECORD")
        q.model.validate(p["screen_basis"])
        # The current canonical source may be different only after an exact
        # proved plan-only replacement. The unchanged original source is
        # sufficient for legacy screen receipts without a subject hash.
        need(row.get("screen_source")==p["original_source"] or
             isinstance(row.get("screen_subject_sha256"),str) and
             SHA.fullmatch(row["screen_subject_sha256"]) and
             row["screen_subject_sha256"]==subject_hash(q.issues[n],q.project),
             "SCREEN_RETRY_CACHED_SUBJECT")
        return not material or matching_material(q,n,finish)
    except (ValueError,KeyError,TypeError,IndexError,AttributeError):return False


def matching_material(q,n,row):
    # Presentation equivalence is never a substitute for the original evidence.
    ticket = q.info[n].get("ticket")
    if not ticket or not ticket["links"] or "comparison_material_sha256" not in row:
        return True
    from . import research_intake
    try:
        candidates = row["candidate_sources"]
        return (row["basis"]==q.basis and
                all(q.info[k]["source"]==v for k,v in candidates.items()) and
                research_intake.comparison_material(q,n,candidates)==row["comparison_material_sha256"])
    except (ValueError, KeyError, OSError):
        return False


def usable(q,n,row):
    return (cached_valid(q,n,row,material=True) and canonical(q,n,row) and isinstance(row.get("screen_actor"),str)
            and bool(JOB.fullmatch(row["screen_actor"])) and row["screen_actor"]!="inspection"
            and row.get("screen_source")==q.info[n]["source"] and matching_material(q,n,row)
            and isinstance(row.get("screening"),dict)
            and row["screening"].get("source") in ("screen", "initial_research_v1")
            and row["screening"].get("actor")==row["screen_actor"])


def _screen_finish(q,n,row,board):
    need(decision_result(row)
         and row.get("issue")==n and row.get("released") is True and not row.get("resources")
         and canonical(q,n,row),"SCREEN_RETRY_NOT_CANONICAL")
    actor=row.get("screen_actor");source=row.get("source")
    need(isinstance(actor,str) and JOB.fullmatch(actor) and actor!="inspection"
         and row.get("thread")==actor and row.get("screen_source")==source
         and isinstance(source,str) and SHA.fullmatch(source)
         and isinstance(row.get("comparison"),str) and SHA.fullmatch(row["comparison"])
         and isinstance(row.get("screening"),dict)
         and set(row["screening"])=={"reason","source","actor"}
         and row["screening"]["actor"]==actor
         and isinstance(row["screening"]["reason"],str) and bool(row["screening"]["reason"].strip())
         and isinstance(row.get("job"),str) and JOB.fullmatch(row["job"])
         and row["job"] not in board["active"] and not any(a["issue"]==n for a in board["active"].values())
         and row["basis"]==board["basis"] and row["base"]==board["basis"]["commit"],
         "SCREEN_RETRY_FINISH_PROOF")
    q.model.validate(row["basis"])


def recover(q,n,current):
    """Verify the newest terminal screen's exact historical state receipt.

    This is invoked for explicit retry only, not every queue poll. Missing or
    unparsable historical evidence conservatively returns no reuse. No remote
    writes, no inference from a matching owner comment alone.
    """
    if (not q.project.workflow or q.missing or q.rows.get(n)!=current
            or current.get("state")=="duplicate" or current.get("match")=="duplicate"):return None
    notes={}
    try:
        notes.update(ledger_bodies(q,n))
        for c in q.issues[n]["notes"]:
            body=c["body"]
            if q.board["version"] == 4 and body.startswith(q.project.record_marker+"\nWorkflow display v4 "):
                continue
            if (c.get("user") or {}).get("login")!=q.project.owner or not body.startswith(q.project.record_marker):continue
            h=sha(body.encode())
            need(h not in notes,"SCREEN_RETRY_DUPLICATE_RECEIPT")
            notes[h]=body
        # Avoid a state-history walk for genuinely unscreened tickets.
        decoded={h:decode(body,q.project) for h,body in notes.items()}
        if not any(decision_job(row) and row.get("event")=="finish" for row in decoded.values()):
            return None
        from . import same_ref
        same_ref.current(q.project,q.rev,q.board,q.issues)
        expected=q.rev;seq=q.board["seq"];stage="find"
        child=None;child_rev=None
        finish=None;finish_ref=None;finish_hash=None;running=None;running_ref=None;running_hash=None;transitions=set()
        for rev,board,parent in q.store.state_history(q.rev):
            need(rev==expected and isinstance(board,dict) and board.get("version") in (3,4)
                 and type(board.get("seq")) is int and board["seq"]==seq
                 and isinstance(board.get("heads"),dict) and isinstance(board.get("active"),dict),
                 "SCREEN_RETRY_HISTORY")
            if child is None:
                need(board==q.board and board["project"]==q.project.identity,"SCREEN_RETRY_HISTORY_TIP")
            else:
                same_ref.edge(q.project,rev,board,child_rev,child,screen=True)
                if child["heads"].get(n)!=board["heads"].get(n):
                    newer=child["heads"][n]
                    need(decoded[newer]["seq"]==child["seq"] and
                         confirmed_edge(q,child,n,newer,notes[newer]),"SCREEN_RETRY_REWOUND_HEAD")
            child,child_rev=board,rev
            t=board.get("transition")
            if t is not None:
                need(isinstance(t,str) and re.fullmatch(r"[a-f0-9]{32}",t) and t not in transitions,"SCREEN_RETRY_HISTORY_TRANSITION")
                transitions.add(t)
            h=board["heads"].get(n)
            if h is None:return None
            need(h in notes,"SCREEN_RETRY_HISTORY_RECEIPT")
            row=decoded[h]
            need(row.get("issue")==n and type(row.get("seq")) is int and row["seq"]<=seq,"SCREEN_RETRY_HISTORY_RECORD")
            need(row.get("state")!="duplicate" and row.get("match")!="duplicate","SCREEN_RETRY_DUPLICATE")
            if stage=="find":
                if decision_job(row) and row.get("event")=="finish":
                    # A latest duplicate/uncertain screen is not a canonical
                    # proof and may not be bypassed by an earlier new result.
                    need(decision_result(row) and canonical(q,n,row),"SCREEN_RETRY_NOT_CANONICAL")
                    if row["seq"]==seq:
                        _screen_finish(q,n,row,board)
                        need(confirmed_edge(q,board,n,h,notes[h]),"SCREEN_RETRY_FINISH_EDGE")
                        finish=row;finish_ref=rev;finish_hash=h;stage="running"
                elif decision_job(row):
                    # An intervening new/failed screen supersedes the old proof.
                    return None
            elif stage=="running":
                need(same_decision_job(row,finish) and row.get("event")=="start" and row.get("state")=="running"
                     and row.get("thread")==finish["screen_actor"]
                     and all(row.get(k)==finish.get(k) for k in ("issue","job","source","basis","base","comparison","comparison_issues"))
                     and board["basis"]==row["basis"] and board["active"].get(row["job"])=={"issue":n,"job":row["job"]},
                     "SCREEN_RETRY_RUNNING_PROOF")
                if running is None:running=row
                need(row==running,"SCREEN_RETRY_RUNNING_CHANGED")
                if row["seq"]==seq:
                    need(confirmed_edge(q,board,n,h,notes[h]),"SCREEN_RETRY_START_EDGE")
                    running_ref=rev;running_hash=h;stage="assigned"
            else:
                need(same_decision_job(row,finish) and row.get("event") in ("claim","resume")
                     and row.get("state")=="assigned" and row.get("thread") is None
                     and board["basis"]==row["basis"] and board["active"].get(row["job"])=={"issue":n,"job":row["job"]}
                     and running==dict(row,state="running",thread=running["thread"],event="start",
                                       seq=running["seq"],at=running["at"]),
                     "SCREEN_RETRY_ASSIGNED_PROOF")
                if row["seq"]!=seq:
                    expected=parent;seq-=1
                    continue
                need(confirmed_edge(q,board,n,h,notes[h]),"SCREEN_RETRY_ASSIGN_EDGE")
                need(matching_material(q,n,finish),"SCREEN_RETRY_MATERIAL_CHANGED")
                source=q.info[n]["source"]
                original_subject=finish.get("screen_subject_sha256")
                latest_subject=subject_hash(q.issues[n],q.project)
                need(finish["screen_source"]==source or (isinstance(original_subject,str)
                     and SHA.fullmatch(original_subject) and original_subject==latest_subject),
                     "SCREEN_RETRY_SUBJECT_CHANGED")
                # Existing carried metadata, if present, must agree with the
                # authentic result. The screen_source may have been refreshed
                # by an earlier provable plan-only retry.
                carried={k:current[k] for k in FIELDS if k in current}
                need(not carried or set(carried)==set(FIELDS) and all(
                    carried[k]==finish[k] for k in FIELDS if k!="screen_source")
                    and (carried["screen_source"]==finish["screen_source"] or
                         isinstance(current.get("screen_retry_proof"),dict)
                         and current["screen_retry_proof"].get("receipt_sha256")==finish_hash),
                     "SCREEN_RETRY_CARRIED_MISMATCH")
                return {k:finish[k] for k in FIELDS}|{"screen_source":source,
                    "screen_subject_sha256":original_subject,
                    "screen_retry_proof":{"version":2,"receipt_sha256":finish_hash,"start_receipt_sha256":running_hash,
                    "assigned_receipt_sha256":h,"screen_seq":finish["seq"],
                    "screen_job":finish["job"],"screen_basis":finish["basis"],
                    "original_source":finish["screen_source"],"screen_ref":finish_ref,
                    "start_ref":running_ref,"assigned_ref":rev}}
            expected=parent;seq-=1
        return None
    except (ValueError,KeyError,TypeError,AttributeError,IndexError,RuntimeError,OSError,subprocess.SubprocessError):
        return None
