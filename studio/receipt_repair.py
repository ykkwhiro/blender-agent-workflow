"""Explicit drained recovery of legacy completed inspection receipts.
Only a normal intake head/comment may be added; never create another Issue.
"""
import re
from .api import data, sha, need

def content(event,f,i):
    fid=f["id"]; marker="<!-- workflow-finding:"+fid+" -->"
    title,body=i["title"],i["body"]
    m=re.fullmatch(r"状態：問題発見\n## 問題点\n([\s\S]+?)\n## リファレンス\n([\s\S]+?)\n## 方針\n"+re.escape(marker),body)
    need(m and body.count(marker)==1 and sha(data([event,title,m[1],m[2]]))==fid,"REPAIR_FINDING_CONTENT")
    if "title" in f:
        need((f["title"],f["body"],f["marker"])==(title,body,marker),"REPAIR_FINDING_CHANGED")

def target(q,n):
    from .dispatch import token
    hits=[(r,f) for r in q.inspections.values() for f in r["findings"] if f.get("issue")==n]
    need(len(hits)==1,"REPAIR_RECEIPT_UNIQUE")
    r,f=hits[0];fid=f["id"]
    need(r["state"]=="complete" and set(f)=={"id","issue","state"} and f["state"]=="created"
         and type(fid) is str and re.fullmatch("[a-f0-9]{64}",fid),"REPAIR_COMPLETE_RECEIPT")
    need(sum(a.get("id")==fid for e in q.inspections.values() for a in e["findings"])==1,"REPAIR_FINDING_UNIQUE")
    need(token(r["thread"])!="inspection" and token(r["job"]),"REPAIR_ACTOR")
    i=q.issues[n]
    need(i["number"]==int(n) and (i.get("user") or {}).get("login")==q.project.owner,"REPAIR_ISSUE_OWNER")
    marker="<!-- workflow-finding:"+fid+" -->"
    need([k for k,v in q.issues.items() if marker in (v.get("body") or "")]==[n],"REPAIR_MARKER_UNIQUE")
    content(r["event"],f,i)
    return r,f,i

def canonical_root(q,b):
    """Require a preserved, canonical seq0 initialization; fail closed on legacy
    chains lacking that anchor (even if their first visible claim is seq1)."""
    from datetime import datetime
    from .inspection_flow import event_key
    need(set(b)=={"version","project","seq","active","heads","pending","basis","inspection_events"}
         and b["version"]==3 and b["seq"]==0 and type(b["project"]) is str
         and re.fullmatch("[a-f0-9]{64}",b["project"]) and b["active"]=={} and b["heads"]=={}
         and b["pending"] is None and b["basis"]==q.project.model["seed"],"REPAIR_HISTORY_ROOT")
    events=b["inspection_events"]
    need(type(events) is dict and set(events)=={event_key(b["basis"],p) for p in q.project.workflow["perspectives"]},
         "REPAIR_HISTORY_ROOT")
    for k,e in events.items():
        need(set(e)=={"at","basis","event","findings","issue","perspective","role","state"}
             and e["state"]=="waiting" and e["findings"]==[] and e["basis"]==b["basis"]
             and e["event"]==k==event_key(b["basis"],e["perspective"])
             and e["role"]=="inspection" and e["issue"]=="inspection:"+k
             and type(e["at"]) is str and datetime.fromisoformat(e["at"]).tzinfo is not None,
             "REPAIR_HISTORY_ROOT")

def history_schema(q,b):
    """Never infer absence from a malformed ancestor board."""
    from .inspection_flow import event_key
    need(type(b) is dict and b.get("version") in (3,4) and type(b.get("seq")) is int and b["seq"]>=0
         and type(b.get("project")) is str and re.fullmatch("[a-f0-9]{64}",b["project"])
         and type(b.get("active")) is dict and type(b.get("heads")) is dict
         and "pending" in b and type(b.get("inspection_events")) is dict,
         "REPAIR_HISTORY_SCHEMA")
    q.model.validate(b["basis"])
    need(all(type(n) is str and re.fullmatch("[1-9][0-9]*",n) and type(h) is str
             and re.fullmatch("[a-f0-9]{64}",h) for n,h in b["heads"].items()),
         "REPAIR_HISTORY_SCHEMA")
    active_issues=set()
    for job,a in b["active"].items():
        need(type(job) is str and re.fullmatch("[A-Za-z0-9_.:-]{1,125}",job)
             and type(a) is dict and set(a) in ({"issue","job"},{"issue","job","grant"})
             and a["job"]==job and type(a["issue"]) is str and a["issue"] in b["heads"]
             and a["issue"] not in active_issues and ("grant" not in a or
                 type(a["grant"]) is str and re.fullmatch("[A-Za-z0-9_.:-]{1,125}",a["grant"])),
             "REPAIR_HISTORY_ACTIVE")
        active_issues.add(a["issue"])
    p=b["pending"]
    need(p is None or type(p) is dict and set(p)=={"issue","body"} and
         type(p["issue"]) is str and type(p["body"]) is str and
         b["heads"].get(p["issue"])==sha(p["body"].encode()),"REPAIR_HISTORY_PENDING")
    ids=set();numbers=set()
    for k,e in b["inspection_events"].items():
        need(type(e) is dict and e["role"]=="inspection" and e["issue"]=="inspection:"+k
             and e["event"]==k==event_key(e["basis"],e["perspective"]) and
             e["perspective"] in q.project.workflow["perspectives"] and
             e["state"] in ("waiting","assigned","running","held","publishing","complete")
             and type(e["findings"]) is list,"REPAIR_HISTORY_SCHEMA")
        q.model.validate(e["basis"])
        fs=e["findings"]
        need(e["state"] in ("publishing","complete") or not fs,"REPAIR_HISTORY_SCHEMA")
        need(e["state"]!="publishing" or fs,"REPAIR_HISTORY_SCHEMA")
        for a in fs:
            need(type(a) is dict and type(a.get("id")) is str and re.fullmatch("[a-f0-9]{64}",a["id"])
                 and a["id"] not in ids,"REPAIR_HISTORY_SCHEMA")
            ids.add(a["id"])
            st=a["state"]
            if e["state"]=="complete":
                need(st=="created" and set(a)=={"id","issue","state"},"REPAIR_HISTORY_SCHEMA")
            else:
                need(st in ("waiting","posting","created") and
                     set(a)==({"id","title","body","marker","state"}|({"issue"} if st=="created" else set())),
                     "REPAIR_HISTORY_SCHEMA")
                content(k,a,{"title":a["title"],"body":a["body"]})
            if st=="created":
                n=a["issue"]
                need(type(n) is str and re.fullmatch("[1-9][0-9]*",n) and n not in numbers,
                     "REPAIR_HISTORY_SCHEMA")
                numbers.add(n)

def prove(q,n,r,f,i):
    # Read the *entire* pinned parent chain; never accept caller proof.
    states=[];running=False;assigned=False;completed=False;created=False;root=False
    previous=None;count=0
    for rev,b,parent in q.store.state_history(q.rev):
        history_schema(q,b)
        if previous is None:need(rev==q.rev and data(b)==data(q.board),"REPAIR_HISTORY_TIP")
        else:need(rev==previous[0] and b["seq"]==previous[1]-1,"REPAIR_HISTORY_CHAIN")
        need(type(b["seq"]) is int and b["seq"]>=0,"REPAIR_HISTORY_SEQ")
        previous=(parent,b["seq"]);count+=1
        need(n not in b["heads"] and (b.get("pending") or {}).get("issue")!=n,"REPAIR_HISTORICAL_HEAD")
        events=b.get("inspection_events") or {}
        e=events.get(r["event"])
        hits=[(x,a) for x in events.values() for a in x["findings"] if a.get("id")==f["id"] or a.get("issue")==n]
        need(len(hits)<=1,"REPAIR_HISTORY_RECEIPT_UNIQUE")
        if e:
            need(all(e[k]==r[k] for k in ("event","perspective","basis","role","issue")),"REPAIR_HISTORY_EVENT")
        if not hits:
            if e and e["state"]=="running" and e.get("job")==r["job"] and e.get("thread")==r["thread"]:
                need(created and states and not assigned,"REPAIR_HISTORY_ORDER");running=True
            elif e and e["state"]=="assigned" and e.get("job")==r["job"] and e.get("thread") is None:
                need(running,"REPAIR_HISTORY_ORDER");assigned=True
            else:
                # A receipt cannot disappear between completion and its
                # producer. Earlier retries/old jobs are outside this finding.
                need(running and assigned,"REPAIR_HISTORY_GAP")
        else:
            owner,a=hits[0]
            need(owner==e and a["id"]==f["id"] and e.get("job")==r["job"] and e.get("thread")==r["thread"],"REPAIR_HISTORY_ACTOR")
            st=a["state"]
            if e["state"]=="complete":
                need(st=="created" and a==f and not states,"REPAIR_HISTORY_COMPLETE");completed=True
            else:
                need(e["state"]=="publishing" and completed and not running and st in ("waiting","posting","created"),"REPAIR_HISTORY_PUBLICATION")
                need(set(a)==({"id","title","body","marker","state"}|({"issue"} if st=="created" else set())),"REPAIR_HISTORY_SCHEMA")
                content(r["event"],a,i)
                if st=="created":need(a["issue"]==n,"REPAIR_HISTORY_CREATED");created=True
                else:need(created,"REPAIR_HISTORY_CREATED")
                rank={"created":2,"posting":1,"waiting":0}
                if states:need(rank[st]<=rank[states[-1]],"REPAIR_HISTORY_ORDER")
                states.append(st)
        if parent is None:
            canonical_root(q,b)
            root=True;break
    need(root and count>1 and running and assigned and completed and created and "waiting" in states and "posting" in states,"REPAIR_HISTORY_PRODUCER")
    return count

def repair(q,x):
    need(set(x)=={"issue","expected_ref","seq","sender_stopped","apply"} and x["sender_stopped"] is True
         and type(x["apply"]) is bool,"REPAIR_FIELDS")
    need(q.rev==x["expected_ref"] and q.board["seq"]==x["seq"],"REPAIR_STALE")
    need(q.project.workflow and not q.legacy and not q.research_only,"REPAIR_WORKFLOW")
    need(not q.active_rows and not q.reserved and not q.missing and not q.outbox_status.get("posting")
         and not q.outbox_status.get("hard_block") and
         all(r["state"] not in ("assigned","running","review_wait") and "quality_pending" not in r for r in q.rows.values())
         and all(e["state"] in ("waiting","held","complete","publishing") and "quality_pending" not in e for e in q.inspections.values()),
         "REPAIR_DRAIN_REQUIRED")
    # A stopped publisher may retain waiting findings and confirmed created
    # receipts. Verify all of them without changing any inspection event.
    # Never unblock an uncertain POST or create a new Issue here.
    seen_ids=set();seen_issues=set()
    for e in q.inspections.values():
        fs=e["findings"]; state=e["state"]
        need(type(fs) is list and (state in ("complete","publishing") or not fs)
             and (state!="publishing" or fs),"REPAIR_DRAIN_FINDINGS")
        for a in fs:
            need(type(a) is dict and type(a.get("id")) is str and re.fullmatch("[a-f0-9]{64}",a["id"])
                 and a["id"] not in seen_ids,"REPAIR_DRAIN_FINDINGS")
            seen_ids.add(a["id"]); st=a.get("state")
            if state=="complete":
                need(set(a)=={"id","issue","state"} and st=="created","REPAIR_DRAIN_FINDINGS")
            else:
                need(state=="publishing" and st in ("waiting","created") and
                     set(a)==({"id","title","body","marker","state"}|({"issue"} if st=="created" else set())),
                     "REPAIR_DRAIN_FINDINGS")
                # The durable full finding must be canonical, including its
                # event-specific digest, even if a later Issue was edited.
                content(e["event"],a,{"title":a["title"],"body":a["body"]})
            mk="<!-- workflow-finding:"+a["id"]+" -->"
            hits=[(k,i) for k,i in q.issues.items() if mk in (i.get("body") or "")]
            if st=="waiting":
                need(not hits,"REPAIR_WAITING_MARKER_EXISTS")
                continue
            n=a["issue"]
            need(type(n) is str and re.fullmatch("[1-9][0-9]*",n) and n not in seen_issues,
                 "REPAIR_DRAIN_FINDINGS")
            seen_issues.add(n)
            # Other complete receipts may need separate history-proven repair.
            # Publishing created receipts MUST already have a normal durable
            # head and owner comment, checked together with all heads below.
            need((state=="complete" and n==x["issue"]) or len(hits)==1 and hits[0][0]==n and
                 hits[0][1]["number"]==int(n) and (hits[0][1].get("user") or {}).get("login")==q.project.owner
                 and (state!="publishing" or hits[0][1]["body"].count(mk)==1),"REPAIR_DRAIN_RECEIPT")
            if state=="publishing":
                need(n in q.board["heads"] and n in q.rows,"REPAIR_PUBLISHING_CREATED_HEAD")
                i=hits[0][1]
                content(e["event"],a,i)
                # A normal head may have advanced to screen/research/worker
                # or a terminal state. Its original discovery intake must
                # remain a unique, exact owner record for this finding.
                from .issue_store import decode
                intake=[]
                for note in i["notes"]:
                    if (note.get("user") or {}).get("login")==q.project.owner and note["body"].startswith(q.project.record_marker):
                        row=decode(note["body"],q.project)
                        if row.get("event")=="intake":
                            intake.append(row)
                need(len(intake)==1 and intake[0].get("role")=="screen" and intake[0].get("state")=="discovered"
                     and intake[0].get("thread") is None and intake[0].get("issue")==n
                     and intake[0].get("job")=="intake-"+a["id"] and intake[0].get("finding_id")==a["id"]
                     and intake[0].get("inspection_event")==e["event"] and
                     type(intake[0].get("seq")) is int and 0<intake[0]["seq"]<=q.rows[n]["seq"],
                     "REPAIR_PUBLISHING_INTAKE")
    for n,h in q.board["heads"].items():
        links=[c for c in q.issues[n]["notes"] if (c.get("user") or {}).get("login")==q.project.owner
               and sha(c["body"].encode())==h]
        need(len(links)==1,"REPAIR_DRAIN_RECORD")
    need("pending" in q.board,"REPAIR_PENDING_MISMATCH")
    pending=q.board["pending"]
    if pending is not None:
        need(type(pending) is dict and set(pending)=={"issue","body"} and
             q.board["heads"].get(pending["issue"])==sha(pending["body"].encode())
             and pending["issue"] in q.rows,"REPAIR_PENDING_MISMATCH")
    n=x["issue"];need(type(n) is str and re.fullmatch("[1-9][0-9]*",n),"REPAIR_ISSUE")
    # Read-only plan also authenticates the configured private owner.
    repo=q.store.api("")
    need(q.store.api("user")["login"]==q.project.owner and repo["full_name"]==q.project.repository
         and repo["private"] and repo["permissions"]["push"],"REPAIR_OWNER_REQUIRED")
    r,f,i=target(q,n)
    if n in q.board["heads"]:
        row=q.rows[n]
        need(row.get("event")=="intake" and row.get("state")=="discovered" and row.get("finding_id")==f["id"]
             and row.get("inspection_event")==r["event"] and row.get("job")=="intake-"+f["id"]
             and len(i["notes"])==i["comments"]==1 and sha(i["notes"][0]["body"].encode())==q.board["heads"][n]
             and (i["notes"][0].get("user") or {}).get("login")==q.project.owner,"REPAIR_EXISTING_HEAD")
        return {"already_registered":n,"launch":False,"run":False,"seq":q.board["seq"]}
    need(n not in q.rows and not q.info[n]["blocked"] and i["comments"]==0 and i["notes"]==[]
         and (q.board.get("pending") or {}).get("issue")!=n,"REPAIR_RECORD_EXISTS")
    count=prove(q,n,r,f,i)
    if not x["apply"]:return {"verified":True,"issue":n,"finding_id":f["id"],"inspection_event":r["event"],
                              "history_count":count,"expected_ref":q.rev,"seq":q.board["seq"],"launch":False,"run":False}
    # Recheck global marker uniqueness and comments before the normal intake CAS.
    rev,board,issues=q.store.snapshot()
    need(rev==q.rev and data(board)==data(q.board) and data(issues)==data(q.issues),"REPAIR_SNAPSHOT_CHANGED")
    d=q.info[n]
    entry=dict(issue=n,job="intake-"+f["id"],role="screen",state="discovered",thread=None,
               priority=d["priority"],source=d["source"],basis=q.basis,base=q.basis["commit"],
               finding_id=f["id"],inspection_event=r["event"],released=True)
    return q.save(entry,"intake",{"poll":True,"registered_issue":n,"repaired_created_receipt":True})
