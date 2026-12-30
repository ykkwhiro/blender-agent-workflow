"""Durable read-only inspection events and verified Issue creation outbox.
The inspection agent supplies findings, never arbitrary repository operations.
"""
from datetime import UTC,datetime
import re,secrets
from .api import data,sha,need
from .intake import text
from . import inspection_inputs, work_routes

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
        need(k==r["event"]==inspection_inputs.record_key(r) and r["perspective"] in q.project.workflow["perspectives"],"INSPECTION_IDENTITY")
        need(r["state"] in ("waiting","assigned","running","publishing","complete","held"),"INSPECTION_STATE")
        need(r["role"]=="inspection" and r["issue"]=="inspection:"+k,"INSPECTION_IDENTITY")
        q.model.validate(r["basis"])
        if "superseded_by" in r:
            target = events.get(r["superseded_by"])
            need(r["state"] == "held" and r["findings"] == [] and "job" not in r
                 and "thread" not in r and target and target["state"] == "complete" and target["findings"] == []
                 and set(r.get("inspection_commits", {})) == {"assigned","running","complete"}
                 and re.fullmatch("[a-f0-9]{40}",r.get("inception_commit",""))
                 and len(set(r["inspection_commits"].values())) == 3
                 and all(re.fullmatch("[a-f0-9]{40}", ref) for ref in r["inspection_commits"].values())
                 and "inputs" not in r and "inputs" not in target
                 and target["perspective"] == r["perspective"] and target["basis"] != r["basis"]
                 and target["seq"] < r["seq"] <= q.board["seq"]
                 and r.get("inspection_spec") == inspection_spec(q.project)
                 and r.get("receipt_sha256") == sha(data(target)), "INSPECTION_SUPERSESSION")
    return events

# The v1 inspection specification is project-wide. Project.identity pins
# workflow_v1 and quality_v1, and supported same-ref migrations preserve both.
# Never infer equivalence for an extended event schema or a retried wait.
_PRISTINE = {"at", "basis", "event", "findings", "issue", "perspective", "role", "state"}


def inspection_spec(project):
    return sha(data([project.workflow, project.cfg["quality_v1"]]))


def _candidates(q):
    """Read-only plan from validated events on this exact board revision."""
    if (not q.project.workflow or q.missing or q.active_rows or q.reserved
            or any(r.get("quality_pending") for r in q.rows.values()) or q.board["project"] != q.project.identity
            or not q.board.get("basis_updated_at")
            or any(v for k, v in q.outbox_status.items() if k != "prefer_claim")):
        return {}
    changes = {}
    for key, old in q.inspections.items():
        if (set(old) != _PRISTINE or old["state"] != "waiting" or old["findings"] != []
                or old["basis"]["commit"] == q.basis["commit"]):
            continue
        current = q.inspections.get(event_key(q.basis, old["perspective"]))
        extra = {"work_route"} if current and work_routes.bound(current.get("work_route")) else set()
        if (not current or set(current) != _PRISTINE | {"seq", "job", "thread"} | extra
                or current["state"] != "complete" or current["basis"] != q.basis
                or current["perspective"] != old["perspective"]
                or type(current["seq"]) is not int or not 3 <= current["seq"] <= q.board["seq"]
                or not re.fullmatch("[a-f0-9]{32}", current["job"] or "")
                or not re.fullmatch("[A-Za-z0-9_.:-]{1,125}", current["thread"] or "")
                or current["thread"] == "inspection" or current["job"] in q.active_rows):
            continue
        if current["findings"] != [] or q.board.get("stream_v1", {}).get(current["event"]):
            continue
        try:
            before, update, done = map(datetime.fromisoformat,
                                      (old["at"], q.board["basis_updated_at"], current["at"]))
            if not (before.tzinfo and before < update <= done):
                continue
        except (ValueError, TypeError):
            continue
        changes[key] = current["event"]
    return changes


def _installation(q, before, after):
    """A new cohort can only appear in the same CAS as a passing review."""
    from .issue_store import decode
    pending = after["pending"]
    if after["version"] == 4:
        from .ledger import receipt
        from .issue_store import encode
        changed = [n for n, h in after["heads"].items() if before["heads"].get(n) != h]
        need(len(changed) == 1, "INSPECTION_LEDGER_HEAD")
        n = changed[0]
        pending = dict(issue=n, body=encode(receipt(after, after["heads"][n], q.project), q.project))
    issue = pending["issue"]
    notes = {sha(c["body"].encode()): c["body"] for c in q.issues[issue]["notes"]
             if c["user"]["login"] == q.project.owner}
    if after["version"] == 4:
        for b in (before, after):
            h = b["heads"][issue]
            notes[h] = encode(receipt(b, h, q.project), q.project)
    prior = decode(notes[before["heads"][issue]], q.project)
    result = decode(notes[after["heads"][issue]], q.project)
    job = result["job"]
    need(before["active"][job] == dict(job=job, issue=issue)
         and after["active"] == {k:v for k,v in before["active"].items() if k != job}
         and after["heads"] == before["heads"] | {issue:sha(pending["body"].encode())}
         and prior["state"] == "running" and prior["event"] == "start"
         and prior["seq"] <= before["seq"]
         and result["state"] == "reviewed" and result["event"] == "finish"
         and result["verdict"] == "pass" and result["released"] is True
         and result["seq"] == after["seq"] and result["at"] == after["basis_updated_at"]
         and result["reviewer"] == result["thread"] != result["worker"]
         and result["role"] == "review" and result["issue"] == issue
         and result["basis"] == before["basis"] and result["candidate"] == after["basis"]
         and all(prior[k] == result[k] for k in
                 ("role", "issue", "thread", "job", "basis", "candidate", "quality_receipt")),
         "INSPECTION_REVIEW")
    receipt = result["quality_receipt"]
    need(receipt["job"] == job and receipt["basis"] == before["basis"]
         and receipt["candidate"] == after["basis"], "INSPECTION_QUALITY")
    events = after["inspection_events"]
    cohort = {event_key(after["basis"], p) for p in q.project.workflow["perspectives"]}
    need(events.keys() - before["inspection_events"].keys() == cohort
         and all(events[k] == v for k,v in before["inspection_events"].items()),
         "INSPECTION_INSTALL")
    for key in cohort:
        row = events[key]
        need(set(row) == _PRISTINE and row["state"] == "waiting" and row["findings"] == []
             and row["basis"] == after["basis"]
             and datetime.fromisoformat(row["at"]) >= datetime.fromisoformat(result["at"]),
             "INSPECTION_INITIAL_ROW")
    return cohort


def _root(q, board):
    from .receipt_repair import canonical_root
    if board["seq"] == 0:
        canonical_root(q, board)
        return
    # The original dispatcher could create the ref on the first seed claim.
    # This is an anchor for later review-created cohorts only, never evidence
    # that a seed event itself was untouched before that first claim.
    need(board["seq"] == 1, "INSPECTION_TRUNCATED_ROOT")
    events = board["inspection_events"]
    assigned = [r for r in events.values() if r["state"] == "assigned"]
    need(len(assigned) == 1, "INSPECTION_ROOT_CLAIM")
    first = assigned[0]
    need(first["seq"] == 1 and first["thread"] is None
         and re.fullmatch("[a-f0-9]{32}", first["job"]), "INSPECTION_ROOT_JOB")
    if "work_route" in first:
        need(work_routes.bound(first["work_route"]), "INSPECTION_ROOT_ROUTE")
    seed = dict(board, seq=0, inspection_events=events.copy())
    del seed["transition"]
    seed["inspection_events"][first["event"]] = dict(
        {k:v for k,v in first.items() if k not in ("seq","thread","job","work_route")}, state="waiting")
    canonical_root(q, seed)


def _prove(q, old_keys, targets):
    """One pinned first-parent walk for the whole batch, not one per event.

    Every edge affecting the replacement must be an exact lifecycle write.
    Interleaved jobs may advance the board, but cannot rewrite that event.
    Every historical wait must survive byte-for-byte from a proven install.
    Continue to the root to exclude deletion and replay before that install.
    """
    from .receipt_repair import history_schema
    targets = set(targets)
    older = set(old_keys)
    origins = {}
    proof = {key: {} for key in targets}
    transitions = set()
    child = None
    expected, seq = q.rev, q.board["seq"]
    for rev, board, parent in q.store.state_history(q.rev):
        history_schema(q, board)
        need(rev == expected and board["seq"] == seq, "INSPECTION_CHAIN")
        if child is None:
            need(data(board) == data(q.board), "INSPECTION_TIP")
        if seq:
            token = board["transition"]
            need(re.fullmatch("[a-f0-9]{32}", token) and token not in transitions,
                 "INSPECTION_TRANSITION")
            transitions.add(token)
        events = board["inspection_events"]
        if child is not None:
            if child["project"] != board["project"]:
                # Only an exact drained additive migration preserves the
                # inspection specification across project identities.
                stamp = sha(data(["additive-v1",rev,child["project"],seq]))[:32]
                need(not board["active"] and child == dict(board, seq=seq+1,
                     project=child["project"], transition=stamp), "INSPECTION_MIGRATION")
            if child["basis"] != board["basis"]:
                cohort = _installation(q, board, child)
                need(not cohort.intersection(origins), "INSPECTION_REPLAY")
                for key in cohort:
                    origins[key] = child_rev
            else:
                need((events.keys() == child["inspection_events"].keys()
                      or inspection_inputs.edge(q.project,board,child))
                     and board.get("basis_updated_at") == child.get("basis_updated_at"),
                     "INSPECTION_EVENT_GAP")
        # Walking backwards, a key can disappear only on its installation
        # edge. No older revision may contain it, even under a different job.
        for key in older:
            if key in origins:
                need(key not in events, "INSPECTION_REAPPEARED")
            else:
                need(events[key] == q.inspections[key], "INSPECTION_OLD_CHANGED")
        if board.get("pending"):
            need(not any(key in board["pending"]["body"] for key in older),
                 "INSPECTION_OLD_RECEIPT")
        if board["basis"] != q.basis:
            need(targets.isdisjoint(events) and targets <= origins.keys(), "INSPECTION_ORIGIN")
            if parent is None:
                _root(q, board)
                if seq == 0:
                    origins.update(dict.fromkeys(events, rev))
                need(older <= origins.keys() and all(set(v) == {"assigned","running","complete"}
                     for v in proof.values()), "INSPECTION_INCOMPLETE_CHAIN")
                return proof, {key: origins[key] for key in older}
            child, child_rev = board, rev
            expected, seq = parent, seq-1
            continue
        need(board["project"] == q.project.identity and not targets.intersection(origins)
             and board["basis_updated_at"] == q.board["basis_updated_at"], "INSPECTION_BASIS")
        for key in targets:
            row, final = events[key], q.inspections[key]
            need(final["job"] not in board["active"]
                 and all(k == key or e.get("job") != final["job"] for k, e in events.items()),
                 "INSPECTION_JOB_REUSE")
            need(row["findings"] == [] and row["basis"] == q.basis
                 and row["perspective"] == final["perspective"], "INSPECTION_HISTORY")
            if child is None or data(child["inspection_events"][key]) == data(row):
                continue
            newer = child["inspection_events"][key]
            state = newer["state"]
            previous = {"complete":"running", "running":"assigned", "assigned":"waiting"}
            need(state in previous and row["state"] == previous[state] and state not in proof[key],
                 "INSPECTION_ORDER")
            claimed = row
            if state=="assigned" and "work_route" in newer:
                need(work_routes.bound(newer["work_route"]), "INSPECTION_ROUTE")
                claimed = dict(row,work_route=newer["work_route"])
            need(type(newer["seq"]) is int and newer == dict(
                     claimed, state=state, at=newer["at"], seq=seq+1, job=final["job"],
                     thread=None if state == "assigned" else final["thread"])
                 and datetime.fromisoformat(row["at"]) <= datetime.fromisoformat(newer["at"]),
                 "INSPECTION_ACTOR")
            # Only claim can also consume the outbox preference bit.
            prior = dict(board, seq=seq+1, transition=child["transition"],
                         inspection_events=dict(events, **{key:newer}))
            if state == "assigned" and prior.get("outbox_prefer_claim"):
                prior["outbox_prefer_claim"] = False
            from .durable import inspection_proof
            inspection_proof(q,board,child,row,newer,prior)
            need(data(prior) == data(child), "INSPECTION_MIXED_WRITE")
            proof[key][state] = child_rev
        child, child_rev = board, rev
        expected, seq = parent, seq-1
    raise ValueError("INSPECTION_TRUNCATED_HISTORY")


def replacements(q, head=None):
    """Failure to establish provenance never authorizes skipping work."""
    try:
        changes = _candidates(q)
        if not changes or (head is not None and head not in changes):
            return {}, {}
        return changes, _prove(q, changes, changes.values())
    except (ValueError, TypeError, KeyError, AttributeError, IndexError):
        return {}, {}


def supersede(q, head):
    changes, evidence = replacements(q, head)
    if head not in changes:
        return None
    proof, origins = evidence
    # Preserve the v3 held state, never a successful inspection.
    checked = set()
    for basis in [q.basis] + [q.inspections[k]["basis"] for k in changes]:
        if data(basis) not in checked:
            q.store.model.verify_source(q.store.api, basis)
            checked.add(data(basis))
    board = q.board
    board["seq"] += 1
    board["transition"] = secrets.token_hex(16)
    stamp = datetime.now(UTC).isoformat()
    spec = inspection_spec(q.project)
    for key, replacement in changes.items():
        old = q.inspections[key]
        old.update(state="held", reason="superseded by completed current-basis inspection",
                   superseded_by=replacement, superseded_at=stamp, seq=board["seq"],
                   inception_commit=origins[key], inspection_commits=proof[replacement],
                   inspection_spec=spec, receipt_sha256=sha(data(q.inspections[replacement])))
    q.store.authorize()
    q.store.commit(q.rev, board)
    return dict(seq=board["seq"], launch=False, run=False, poll=True, superseded=changes)


def job(q,r):
    return dict(job=r["job"],role="inspection",issue=r["issue"],event=r["event"],perspective=r["perspective"],
                priorities=list(q.project.priorities),max_findings=q.project.workflow["max_findings"],
                base=r["basis"]["commit"],basis=r["basis"],base_branch=r["basis"]["branch"],
                model_sha256=r["basis"]["model_sha256"],allow_edit=False,
                finish_fields=["findings"],model_edits_require_grant=True) | (
                    dict(inputs=r["inputs"],inputs_sha256=r["inputs_sha256"],
                         input_directory=inspection_inputs.DIRECTORY) if "inputs" in r else {})

def commit(q,r,reply):
    q.board["seq"]+=1;q.board["transition"]=secrets.token_hex(16)
    r["seq"]=q.board["seq"];r["at"]=datetime.now(UTC).isoformat()
    from .durable import on_transition
    on_transition(q,r,"start" if reply.get("run") else "inspection_callback",reply)
    q.store.authorize();q.store.commit(q.rev,q.board)
    return dict(seq=r["seq"],job_id=r.get("job"),state=r["state"],launch=False,run=False)|reply

def claim(q,r,route):
    need(r["findings"] == [], "INSPECTION_PENDING_FINDINGS")
    q.store.model.verify_source(q.store.api,r["basis"])
    if "inputs" in r:
        try:inspection_inputs.verify_files(q,r)
        except ValueError:
            r.update(state="held",reason="INSPECTION_INPUT_CHANGED")
            return commit(q,r,dict(poll=True,event=r["event"],reason=r["reason"]))
    r.update(state="assigned",job=secrets.token_hex(16),thread=None,work_route=work_routes.binding(route))
    return commit(q,r,dict(launch=True,job=job(q,r),work_assignment=route))

def callback(q,r,cmd,x,pinned_route):
    if cmd in ("start","resume","check","report-finding","finish"):
        inspection_inputs.verify_files(q,r)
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
        return commit(q,r,dict(launch=True,job=job(q,r),work_assignment=pinned_route))
    if cmd=="release":
        need(r["state"]=="assigned" and x["seq"]==r["seq"],"STALE_RELEASE")
        r.update(state="held",reason=text(x["reason"]))
        return commit(q,r,dict(released=True,poll=True))
    need(r["state"]=="running" and r["thread"]==x["thread"],"WRONG_THREAD")
    if cmd=="check":return dict(valid=True,run=False,launch=False,seq=r["seq"])
    if cmd=="report-finding":
        from .finding_stream import submit
        return submit(q,r,x)
    need(not any(f["state"] == "posting" for f in
                 q.board.get("stream_v1", {}).get(r["event"], {}).values()), "STREAM_RECONCILE")
    if cmd=="fail":
        r.update(state="held",reason=text(x["reason"]))
        return commit(q,r,dict(released=True,poll=True))
    need(cmd=="finish","INVALID_INSPECTION_ACTION")
    findings=x["findings"]
    rows = finding_rows(q, r, findings)
    streamed = q.board.get("stream_v1", {}).get(r["event"], {})
    rows = [f for f in rows if f["id"] not in streamed]
    need(len(rows) + len(streamed) <= q.project.workflow["max_findings"], "FINDINGS_LIMIT")
    r.update(state="publishing" if rows else "complete",findings=rows)
    return commit(q,r,dict(released=True,poll=True))

def finding_rows(q, r, findings):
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
    return rows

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
    from .finding_stream import pending
    hidden.update(pending(q))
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
    need("superseded_by" not in r,"INSPECTION_SUPERSEDED")
    if r["state"]=="held":
        inspection_inputs.verify_files(q,r)
        r.update(state="waiting",findings=[],thread=None,reason=text(x["reason"]))
    else:
        need(r["state"]=="publishing" and x.get("confirmed_no_issue_created") is True,"INSPECTION_RETRY_CONFIRM")
        f=next((a for a in r["findings"] if a["state"]=="posting"),None)
        need(f and not any(f["marker"] in (i["body"] or "") for i in q.issues.values()),"RECONCILE_EXISTING_RECEIPT")
        f["state"]="waiting"
    return commit(q,r,{"poll":True})
