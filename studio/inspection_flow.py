"""Durable read-only inspection events and verified Issue creation outbox.
The inspection agent supplies findings, never arbitrary repository operations.
"""
from datetime import UTC,datetime
import re,secrets
from .api import data,sha,need
from .intake import text

def event_key(basis,perspective):
    return sha(data([basis,perspective]))

def append_events(board,project,basis,at=None):
    if not project.workflow:return
    events=board.setdefault("inspection_events",{})
    for perspective in project.workflow["perspectives"]:
        k=event_key(basis,perspective)
        events.setdefault(k,dict(event=k,basis=basis.copy(),perspective=perspective,state="waiting",
                                 role="inspection",issue="inspection:"+k,findings=[],at=at or datetime.now(UTC).isoformat()))

def validate(q):
    if not q.project.workflow:
        need(not q.board.get("inspection_events"),"WORKFLOW_CONFIG_REQUIRED")
        return {}
    events=q.board.get("inspection_events",{})
    need(isinstance(events,dict),"INSPECTION_EVENTS")
    for k,r in events.items():
        need(k==r["event"]==event_key(r["basis"],r["perspective"]) and r["perspective"] in q.project.workflow["perspectives"],"INSPECTION_IDENTITY")
        need(r["state"] in ("waiting","assigned","running","publishing","complete","held"),"INSPECTION_STATE")
        need(r["role"]=="inspection" and r["issue"]=="inspection:"+k,"INSPECTION_IDENTITY")
        q.model.validate(r["basis"])
    return events

def job(q,r):
    return dict(job=r["job"],role="inspection",issue=r["issue"],event=r["event"],perspective=r["perspective"],
                base=r["basis"]["commit"],basis=r["basis"],base_branch=r["basis"]["branch"],
                model_sha256=r["basis"]["model_sha256"],allow_edit=False,
                finish_fields=["findings"],model_edits_require_grant=True)

def commit(q,r,reply):
    q.board["seq"]+=1;q.board["transition"]=secrets.token_hex(16)
    r["seq"]=q.board["seq"];r["at"]=datetime.now(UTC).isoformat()
    q.store.authorize();q.store.commit(q.rev,q.board)
    return dict(seq=r["seq"],job_id=r.get("job"),state=r["state"],launch=False,run=False)|reply

def claim(q,r):
    q.store.model.verify_source(q.store.api,r["basis"])
    r.update(state="assigned",job=secrets.token_hex(16),thread=None)
    return commit(q,r,dict(launch=True,job=job(q,r)))

def callback(q,r,cmd,x):
    if cmd=="start":
        need(r["state"]=="assigned","ALREADY_STARTED")
        from .dispatch import token
        actor=token(x["thread"])
        need(actor!="inspection" and all(a.get("thread")!=actor for a in q.active_rows.values()),"THREAD_BUSY")
        q.store.model.verify_source(q.store.api,r["basis"])
        r.update(state="running",thread=actor)
        return commit(q,r,dict(run=True,grant=None,job=job(q,r)))
    if cmd=="resume":
        need(r["state"]=="assigned" and x["seq"]==r["seq"],"STALE_RESUME")
        r["job"]=secrets.token_hex(16)
        return commit(q,r,dict(launch=True,job=job(q,r)))
    if cmd=="release":
        need(r["state"]=="assigned" and x["seq"]==r["seq"],"STALE_RELEASE")
        r.update(state="held",reason=text(x["reason"]))
        return commit(q,r,dict(released=True,poll=True))
    need(r["state"]=="running" and r["thread"]==x["thread"],"WRONG_THREAD")
    if cmd=="check":return dict(valid=True,run=False,launch=False,seq=r["seq"])
    if cmd=="fail":
        r.update(state="held",reason=text(x["reason"]))
        return commit(q,r,dict(released=True,poll=True))
    need(cmd=="finish","INVALID_INSPECTION_ACTION")
    findings=x["findings"]
    need(type(findings) is list and len(findings)<=q.project.workflow["max_findings"],"FINDINGS_LIMIT")
    rows=[]
    for f in findings:
        need(type(f) is dict and set(f)=={"title","problem","reference","priority"},"FINDING_FIELDS")
        priority=f["priority"]
        need(type(priority) is str and priority in q.project.priorities,"PRIORITY")
        title="["+priority+"] "+text(f["title"]);problem=text(f["problem"]);ref=text(f["reference"])
        need(len(title)<=240 and not re.search(r"[\r\n]",title),"ISSUE_TITLE")
        # No nested fake state, section or marker; use a bounded plain description.
        for value in (title,problem,ref):
            need("<!--" not in value and not re.search(r"(?m)^(?:##\s*)?(?:問題点?|リファレンス|参照|解決方針|方針)(?:[：:]|\s*$)",value),"FINDING_MARKER")
        fid=sha(data([r["event"],title,problem,ref]))
        if any(item["id"]==fid for item in rows):continue
        marker="<!-- workflow-finding:"+fid+" -->"
        body="状態：問題発見\n## 問題点\n"+problem+"\n## リファレンス\n"+ref+"\n## 方針\n"+marker
        rows.append(dict(id=fid,title=title,body=body,marker=marker,state="waiting"))
    r.update(state="publishing" if rows else "complete",findings=rows)
    return commit(q,r,dict(released=True,poll=True))

def markers(q,f):
    marker=f.get("marker","<!-- workflow-finding:"+f["id"]+" -->")
    return [(n,i) for n,i in q.issues.items() if marker in (i.get("body") or "")]

def next_event(q):
    """One publication stream; uncertain POST has priority over all claims."""
    publishing=[r for r in q.inspections.values() if r["state"]=="publishing"]
    pending=[r for r in publishing if any(f["state"]=="posting" for f in r["findings"])]
    need(sum(f["state"]=="posting" for r in publishing for f in r["findings"])<=1,"MULTIPLE_PENDING_ISSUE_POSTS")
    return min(pending or publishing,key=lambda r:(r.get("seq",0),r["event"]),default=None)

def publication_state(q):
    """Unconfirmed generated tickets are not claimable or comparison targets."""
    hidden=set();waiting=posting=created=unregistered=completed_unregistered=0;hard_block=False
    for r in q.inspections.values():
        if r["state"]=="complete":
            for f in r["findings"]:
                if f.get("state")=="created" and f.get("issue") not in q.board["heads"]:
                    completed_unregistered+=1;hidden.add(f.get("issue"))
            continue
        if r["state"]!="publishing":continue
        for f in r["findings"]:
            state=f["state"]
            if state=="created":
                created+=1
                if f["issue"] not in q.board["heads"]:
                    unregistered+=1;hidden.add(f["issue"])
                continue
            if state=="waiting":waiting+=1
            elif state=="posting":posting+=1
            else:raise ValueError("FINDING_STATE")
            hits=markers(q,f)
            hidden.update(n for n,_ in hits if n not in q.board["heads"])
            if state=="posting":
                hard_block=hard_block or len(hits)!=1 or any(i.get("title")!=f.get("title") or i.get("body")!=f.get("body") or i.get("user",{}).get("login")!=q.project.owner for _,i in hits)
    # A committed claim never becomes newly hidden; preserve existing head.
    return hidden,{"publishing":sum(r["state"]=="publishing" for r in q.inspections.values()),"waiting":waiting,"posting":posting,"created":created,"unregistered":unregistered,
                   "completed_unregistered":completed_unregistered,"hard_block":hard_block or posting>1,"prefer_claim":bool(q.board.get("outbox_prefer_claim"))}

def register(q,r,f,n,i,*,previously_created=False):
    """Commit the owner Issue receipt and its formal discovery head together.

    A lost comment acknowledgement uses the existing global pending-comment
    recovery. If a head already exists (old launcher), never replace it.
    """
    need(i.get("user",{}).get("login")==q.project.owner,"FINDING_RECEIPT_CHANGED")
    if previously_created:
        need(f["issue"]==n and ("<!-- workflow-finding:"+f["id"]+" -->") in (i.get("body") or ""),"FINDING_RECEIPT_CHANGED")
    else:
        need(i["title"]==f["title"] and i["body"]==f["body"],"FINDING_RECEIPT_CHANGED")
    f.update(state="created",issue=n)
    q.board["outbox_prefer_claim"]=True
    if n in q.board["heads"]:
        return commit(q,r,{"poll":True,"created_issue":n,"registered_issue":n,"head_preserved":True})
    # Same CAS protects both the created receipt and discover head. The comment
    # source intentionally excludes existing machine record comments.
    r["seq"]=q.board["seq"]+1;r["at"]=datetime.now(UTC).isoformat()
    d=q.info[n]
    entry=dict(issue=n,job="intake-"+f["id"],role="screen",state="discovered",thread=None,
               priority=d["priority"],source=d["source"],basis=q.basis,base=q.basis["commit"],
               finding_id=f["id"],inspection_event=r["event"],released=True)
    return q.save(entry,"intake",{"poll":True,"created_issue":n,"registered_issue":n})

def publish_next(q,r):
    """Persist a posting intent before calling Issue API. Repair by exact marker.

    One confirmed Issue is registered immediately. An old created receipt
    without a head is backfilled without posting another Issue.
    Unknown POST outcomes are never retried automatically.
    """
    f=next((f for f in r["findings"] if f["state"]=="posting"),None)
    if f is None:
        old=next((f for f in r["findings"] if f["state"]=="created" and f["issue"] not in q.board["heads"]),None)
        if old is not None:
            hits=markers(q,old)
            need(len(hits)==1 and hits[0][0]==old["issue"],"FINDING_RECEIPT_CHANGED")
            return register(q,r,old,*hits[0],previously_created=True)
        f=next((f for f in r["findings"] if f["state"]!="created"),None)
    if f is None:
        r["state"]="complete";r["findings"]=[{k:x[k] for k in ("id","issue","state")} for x in r["findings"]];return commit(q,r,{"poll":True})
    matches=markers(q,f)
    need(len(matches)<=1,"DUPLICATE_FINDING_RECEIPT")
    if matches:
        return register(q,r,f,*matches[0])
    if f["state"]=="posting":
        return dict(launch=False,run=False,status="needs_repair",reason="issue_create_uncertain; reconcile exact finding marker",finding=f["id"])
    need(f["state"]=="waiting","FINDING_STATE")
    f["state"]="posting"
    result=commit(q,r,{"poll":True})
    # A crash here is intentionally repair-required; avoiding duplicate Issues
    # is more important than automatically repeating an ambiguous external POST.
    q.store.create_issue(f["title"],f["body"])
    return result

def retry(q,event,x):
    r=q.inspections[event]
    need(x.get("seq")==r.get("seq") and x.get("sender_stopped") is True,"INSPECTION_RETRY_CONFIRM")
    if r["state"]=="held":
        r.update(state="waiting",findings=[],thread=None,reason=text(x["reason"]))
    else:
        need(r["state"]=="publishing" and x.get("confirmed_no_issue_created") is True,"INSPECTION_RETRY_CONFIRM")
        f=next((a for a in r["findings"] if a["state"]=="posting"),None)
        need(f and not any(f["marker"] in (i["body"] or "") for i in q.issues.values()),"RECONCILE_EXISTING_RECEIPT")
        f["state"]="waiting"
    return commit(q,r,{"poll":True})
