"""Approve a reviewed whole candidate and additive material dependencies in one CAS.

Trusted operator only. Separate prepare and explicit approved apply. No issue
text or worker callback supplies configuration or proof.
"""
import argparse,re,subprocess,sys,tempfile
from copy import deepcopy
from pathlib import Path
from .api import data,need,sha,jsonfile,unique
from .dispatch import Queue
from .issue_store import GitHub,decode
from .project import load
from .additive_migration import BOARD_FIELDS,verified_outbox
from .quality import check

def validate_pair(old,new):
    need(old.hybrid and new.hybrid and old.workflow and old.cfg.get("quality_v1")
         and old.identity!=new.identity and "geometry_v1" not in old.model
         and "dynamic_v1" not in old.model,"DEPENDENCY_MIGRATION_POLICY")
    a,b=old.model["resources"],new.model["resources"]
    need(a.keys()==b.keys(),"DEPENDENCY_RESOURCE_IDS")
    expected=deepcopy(old.cfg);changes={}
    for k,s in a.items():
        t=b[k]
        if s==t:continue
        need(s["type"]==t["type"]=="material","DEPENDENCY_MATERIAL_ONLY")
        need(set(s["dependencies"])<=set(t["dependencies"])
             and set(s["uv_groups"])<=set(t["uv_groups"])
             and set(s["dependencies"])<set(t["dependencies"]),"DEPENDENCY_NOT_STRICT_ADDITION")
        expected["model"]["resources"][k]=dict(s,dependencies=t["dependencies"],uv_groups=t["uv_groups"])
        changes[k]=dict(dependencies=sorted(set(t["dependencies"])-set(s["dependencies"])),
                       uv_groups=sorted(set(t["uv_groups"])-set(s["uv_groups"])))
    need(changes and expected==new.cfg,"DEPENDENCY_CONFIG_CHANGED")
    for scope in [[k] for k in old.scopes]+[["whole_blend"]]:
        need(set(old.resources_for(scope))<=set(new.resources_for(scope)),"DEPENDENCY_LOCK_REMOVED")
    return changes

def probe(project,model,pointer,*,selectors_only=False):
    model.verify_file(pointer)
    with tempfile.TemporaryDirectory() as tmp:
        p=Path(tmp);req=p/"request.json";out=p/"receipt.json"
        req.write_bytes(data(dict(resources=project.model["resources"],receipt=str(out),selectors_only=selectors_only)))
        script=Path(__file__).resolve().parents[1]/"adapters"/"whole_dependency_runner.py"
        res=subprocess.run(["blender","-b","-t","1","--disable-autoexec",str(model.path(pointer)),
                            "--python-exit-code","2","-P",str(script),"--",str(req)],
                            capture_output=True,text=True,timeout=240)
        need(res.returncode==0 and out.is_file(),"DEPENDENCY_PROBE_FAILED "+(res.stderr or res.stdout)[-1800:])
        model.verify_file(pointer)
        return jsonfile(out)

def compare_models(old,new,changes,a,b):
    need(a["immutable"]==b["immutable"],"DEPENDENCY_NON_APPEARANCE_CHANGED")
    need(a["meshes"].keys()==b["meshes"].keys(),"DEPENDENCY_MESH_IDS")
    uv_allowed={g[3:] for k in changes for g in new.model["resources"][k]["uv_groups"]}
    usage={};implicit_uv_meshes=set()
    for k in changes:
        material=b["materials"][k]
        need(set(changes[k]["dependencies"])<=set(material["reachable_dependencies"]),
             "DEPENDENCY_UNREACHABLE_ADDITION")
        for name in material["meshes"]:
            usage.setdefault(name,set()).update(material["named_attributes"])
            if material["implicit_uv"]:implicit_uv_meshes.add(name)
    new_attributes={}
    for k,m in a["meshes"].items():
        n=b["meshes"][k]
        need(all(m[x]==n[x] for x in m if x not in {"attrs","uv","uv_active","uv_render"}),"DEPENDENCY_MESH_GEOMETRY_CHANGED")
        if m["uv"]:
            need(m["uv_active"]==n["uv_active"] and m["uv_render"]==n["uv_render"],
                 "DEPENDENCY_EXISTING_UV_SELECTION_CHANGED")
        need(all(n["uv"].get(x)==v for x,v in m["uv"].items()),"DEPENDENCY_EXISTING_UV_CHANGED")
        need(all(n["attrs"].get(x)==v for x,v in m["attrs"].items()),"DEPENDENCY_EXISTING_ATTRIBUTE_CHANGED")
        extra=set(n["uv"])-set(m["uv"])
        need(not extra or k in uv_allowed,"DEPENDENCY_UNDECLARED_UV")
        actual_uv_usage=set(usage.get(k,set()))
        if k in implicit_uv_meshes:
            # Blender's default UV is the active render layer. No use of an
            # unrelated newly added layer is inferred from conservative locks.
            actual_uv_usage.update(n["uv_render"] or ([n["uv_active"]] if n["uv_active"] else []))
        need(extra<=actual_uv_usage,"DEPENDENCY_UNREACHABLE_UV")
        extras=set(n["attrs"])-set(m["attrs"])
        if extras:new_attributes[k]={name:n["attrs"][name] for name in sorted(extras)}
        for name in extras-extra:
            domain,kind,_,_=n["attrs"][name]
            need(name in usage.get(k,set()) and domain in ("POINT","CORNER")
                 and kind in ("FLOAT","FLOAT2","FLOAT_COLOR","BYTE_COLOR","FLOAT_VECTOR")
                 and not name.startswith(".") and name not in ("position","normal","material_index"),
                 "DEPENDENCY_UNDECLARED_ATTRIBUTE")
    deps={d for c in changes.values() for d in c["dependencies"]}
    mats={"material:"+new.model["resources"][k]["data"] for k in changes}
    added=set(b["native"])-set(a["native"])
    need(set(a["native"])<=set(b["native"]) and added<=deps,"DEPENDENCY_NATIVE_IDS")
    # Existing non-material dependency content may not be replaced under an
    # old identifier. Existing materials may be edited by the whole worker,
    # but their users and exact declared closure remain checked.
    for k,v in a["native"].items():
        n=b["native"][k]
        if k.startswith("material:"):
            need(v[1]==n[1] and (k in mats or v==n),"DEPENDENCY_MATERIAL_USERS_OR_UNDECLARED_EDIT")
        else:
            need(v[0]==n[0] and v[2]==n[2] and set(v[1])<=set(n[1])
                 and set(n[1])-set(v[1])<=mats|added,"DEPENDENCY_EXISTING_NATIVE_CHANGED")
    need(set(a["graph"])<=set(b["graph"]) and set(b["graph"])-set(a["graph"])==added,"DEPENDENCY_DATA_IDS")
    for k,v in a["graph"].items():
        if k.startswith(("image:","node_group:")):
            need(set(v)<=set(b["graph"][k]) and set(b["graph"][k])-set(v)<=mats|added,"DEPENDENCY_GRAPH_CHANGED")
        else:need(v==b["graph"][k],"DEPENDENCY_GRAPH_CHANGED")
    for k in added:
        need(k.startswith(("image:","node_group:")) and b["graph"][k]
             and set(b["graph"][k])<=mats|added,"DEPENDENCY_FOREIGN_ID")
    for k,v in a["materials"].items():
        n=b["materials"][k]
        need(all(n["dependencies"].get(d)==h for d,h in v["dependencies"].items()),"DEPENDENCY_OLD_CONTENT_CHANGED")
        need(set(n["dependencies"])-set(v["dependencies"])==set(changes.get(k,{}).get("dependencies",[])),"DEPENDENCY_ACTUAL_ADDITIONS")
    return dict(added_ids=sorted(added),new_attributes=new_attributes,material_states=b["materials"],source_model_proof=sha(data(a)),target_model_proof=sha(data(b)))

def review_history(q,r):
    """Verify exact first-parent whole worker and independent reviewer start edges."""
    from .receipt_repair import history_schema
    issue=r["issue"];notes={}
    for c in q.issues[issue]["notes"]:
        if (c.get("user") or {}).get("login")==q.project.owner and c["body"].startswith(q.project.record_marker):
            h=sha(c["body"].encode())
            need(h not in notes,"DEPENDENCY_HISTORY_DUPLICATE_RECORD")
            notes[h]=c["body"]
    expected=q.rev;seq=q.board["seq"]; found={};stage="review_running";transitions=set()
    child=None;child_row=None;start_worker=None
    def start_edge(before,prior,after,later):
        need(prior["state"]=="assigned" and prior["thread"] is None
             and prior["role"]==later["role"] and prior["job"]==later["job"]
             and later==dict(prior,state="running",thread=later["thread"],event="start",
                             seq=after["seq"],at=later["at"]),"DEPENDENCY_ASSIGNED_PREDECESSOR")
        body=notes[after["heads"][issue]]
        want=dict(before,seq=before["seq"]+1,transition=after["transition"],
                  heads=before["heads"]|{issue:sha(body.encode())},pending=dict(issue=issue,body=body))
        need(want==after,"DEPENDENCY_START_EDGE")
    def worker_active(board,row):
        grant=board["active"].get(r["worker_job"],{})
        need(row["job"]==r["worker_job"] and row["role"]=="worker"
             and row["scope"]==["whole_blend"] and row["basis"]==q.basis
             and row["resources"]==q.project.recorded_resources(["whole_blend"])
             and grant.get("job")==r["worker_job"] and grant.get("issue")==issue
             and re.fullmatch("[a-f0-9]{32}",grant.get("grant","")),"DEPENDENCY_WHOLE_GRANT")
    for rev,b,parent in q.store.state_history(q.rev):
        history_schema(q,b)
        need(rev==expected and b["seq"]==seq and b["project"]==q.project.identity,"DEPENDENCY_HISTORY")
        if child is None:need(b==q.board,"DEPENDENCY_HISTORY_TIP")
        mark=b.get("transition","")
        need(re.fullmatch("[a-f0-9]{32}",mark) and mark not in transitions,"DEPENDENCY_HISTORY_TRANSITION")
        transitions.add(mark)
        head=b["heads"].get(issue);need(head in notes,"DEPENDENCY_HISTORY_RECORD")
        row=decode(notes[head],q.project)
        need(row["issue"]==issue and row["seq"]<=seq,"DEPENDENCY_HISTORY_RECORD")
        if stage=="review_running":
            need(row==r and b["active"].get(r["job"])==dict(issue=issue,job=r["job"]),
                 "DEPENDENCY_REVIEW_HISTORY")
            if row["seq"]==seq:
                found["review_start"]=rev;stage="review_assigned"
        elif stage=="review_assigned":
            start_edge(b,row,child,child_row)
            found["review_assigned_snapshot"]=rev;stage="seek_worker_finish"
        elif stage=="seek_worker_finish":
            if row["role"]=="review":
                need(row["state"]=="assigned" and row["thread"] is None
                     and row["event"] in ("claim","resume","quality_ready")
                     and row["candidate"]==r["candidate"] and row["worker_job"]==r["worker_job"]
                     and row["worker"]==r["worker"] and row["scope"]==["whole_blend"]
                     and b["active"].get(row["job"])==dict(job=row["job"],issue=issue),
                     "DEPENDENCY_REVIEW_ASSIGNMENT_HISTORY")
            else:
                need(row["job"]==r["worker_job"] and row["role"]=="worker" and row["event"]=="finish"
                     and row["state"]=="review_wait" and row["candidate"]==r["candidate"]
                     and row["worker"]==r["worker"] and row["thread"]==r["worker"]
                     and row["scope"]==["whole_blend"] and row["changed"]==["whole_blend"]
                     and row["basis"]==q.basis and not row["released"]
                     and row["resources"]==q.project.recorded_resources(["whole_blend"])
                     and row["job"] not in b["active"],"DEPENDENCY_WORKER_HISTORY")
                if row["seq"]==seq:
                    found["worker_finish"]=rev;stage="worker_running"
        elif stage=="worker_running":
            worker_active(b,row)
            need(row["state"]=="running" and row["event"]=="start" and row["thread"]==r["worker"],
                 "DEPENDENCY_WORKER_RUNNING_HISTORY")
            if start_worker is None:start_worker=row
            need(row==start_worker,"DEPENDENCY_WORKER_REPLAY")
            if row["seq"]==seq:
                found["worker_start"]=rev;stage="worker_assigned"
        else:
            worker_active(b,row)
            start_edge(b,row,child,child_row)
            found["worker_assigned_snapshot"]=rev
            return found
        child=b;child_row=row;expected=parent;seq-=1
    raise ValueError("DEPENDENCY_PROVENANCE_MISSING")

def prepare(q,new,job,approval):
    changes=validate_pair(q.project,new)
    need(type(approval) is str and 0<len(approval)<=500 and approval.strip()==approval,"DEPENDENCY_APPROVAL_REFERENCE")
    need(q.rev and q.board["version"]==3 and set(q.board)<=BOARD_FIELDS and not q.missing,"DEPENDENCY_QUEUE_STATE")
    need(set(q.active_rows)=={job} and q.board["active"]=={job:dict(issue=q.active_rows[job]["issue"],job=job)},"DEPENDENCY_DRAIN_ACTIVE")
    r=q.active_rows[job];n=r["issue"]
    need(r["role"]=="review" and r["state"]=="running" and r["event"]=="start"
         and r["scope"]==["whole_blend"] and r["changed"]==["whole_blend"]
         and not r.get("quality_pending") and r["basis"]==q.basis and r["thread"] not in
         ("inspection",r.get("worker"),r.get("researcher"),r.get("screen_actor"))
         and q.reserved and set(q.reserved.values())=={n},"DEPENDENCY_REVIEW_REQUIRED")
    need(all(k==n or v["state"] in {"discovered","screened","ready","reviewed","held","duplicate"} for k,v in q.rows.items())
         and all("quality_pending" not in v for v in q.rows.values()),"DEPENDENCY_DRAIN_REVIEW")
    need(not q.info[n]["blocked"] and q.info[n]["source"]==r["source"],"DEPENDENCY_INPUT_CHANGED")
    verified_outbox(q);need(not q.outbox_status.get("publishing"),"DEPENDENCY_DRAIN_OUTBOX")
    for issue,h in q.board["heads"].items():
        need(sum((c.get("user") or {}).get("login")==q.project.owner and sha(c["body"].encode())==h for c in q.issues[issue]["notes"])==1,"DEPENDENCY_RECEIPT")
    history=review_history(q,r)
    old=q.project;target=GitHub(False,new)
    q.model.proposed(r["candidate"],q.basis,r["worker_job"])
    q.model.verify_source(q.store.api,q.basis)
    q.store.verify_candidate(r["candidate"],q.basis)
    target.model.verify_source(target.api,r["candidate"],q.basis)
    for e in q.inspections.values():
        if e["state"]=="waiting" and e["basis"]!=q.basis:q.model.verify_source(q.store.api,e["basis"])
    old_delta=q.store.delta();new_delta=target.delta()
    old_delta.verify_whole_texts(q.basis,r["candidate"])
    old_pre=old_delta.preflight(q.basis);new_pre=new_delta.preflight(r["candidate"])
    a=probe(old,q.model,q.basis);b=probe(new,target.model,r["candidate"])
    proof=compare_models(old,new,changes,a,b)
    quality_hash=check(new,r["quality_receipt"],q.basis,r["candidate"],job)
    plan=dict(source_identity=old.identity,target_identity=new.identity,source_config=sha(data(old.cfg)),target_config=sha(data(new.cfg)),
              expected_ref=q.rev,seq=q.board["seq"],basis=q.basis,candidate=r["candidate"],job=job,reviewer=r["thread"],
              worker=r["worker"],worker_job=r["worker_job"],review_head=q.board["heads"][n],approval_reference=approval,
              heads_sha256=sha(data(q.board["heads"])),board_sha256=sha(data(q.board)),issues_sha256=sha(data(q.issues)),
              history=history,changes=changes,old_preflight=old_pre,new_preflight=new_pre,proof=proof,quality_receipt_sha256=quality_hash)
    plan["plan_sha256"]=sha(data(plan))
    return plan

def apply(old,new,job,approval,expected,callback,*,stopped=False,approved=False):
    need(stopped and approved and re.fullmatch("[a-f0-9]{64}",expected or ""),"DEPENDENCY_APPROVAL_REQUIRED")
    q=Queue(GitHub(True,old))
    row=q.active_rows.get(job,{})
    need(set(callback)=={"job","thread","base","candidate","verdict","result","quality_receipt_sha256"}
         and callback["job"]==job and callback["thread"]==row.get("thread") and callback["verdict"]=="pass"
         and callback["base"]==q.basis["commit"] and callback["candidate"]==row.get("candidate")
         and callback["quality_receipt_sha256"]==sha(data(row.get("quality_receipt"))),"DEPENDENCY_REVIEW_CALLBACK")
    plan=prepare(q,new,job,approval)
    need(plan["plan_sha256"]==expected,"DEPENDENCY_PLAN_STALE")
    need(set(callback)=={"job","thread","base","candidate","verdict","result","quality_receipt_sha256"}
         and callback["job"]==job and callback["thread"]==plan["reviewer"] and callback["verdict"]=="pass"
         and callback["base"]==plan["basis"]["commit"] and callback["candidate"]==plan["candidate"]
         and callback["quality_receipt_sha256"]==plan["quality_receipt_sha256"],"DEPENDENCY_REVIEW_CALLBACK")
    # Only the trusted entry point supplies this in-memory transition. The
    # existing finish path still checks independent running reviewer and quality.
    need(q.store.snapshot()==(q.rev,q.board,q.issues),"DEPENDENCY_SOURCE_CHANGED")
    before=deepcopy(q.board);old_rows=deepcopy(q.rows);old_outbox=deepcopy(q.outbox_status)
    q._whole_dependency=(new,plan)
    result=q.handle("finish",callback)
    target=Queue(GitHub(False,new))
    need(target.basis==plan["candidate"] and target.board["project"]==new.identity and target.board["seq"]==plan["seq"]+1
         and not target.active_rows and not target.missing and target.rows[result["issue"]]["dependency_transition"]["plan_sha256"]==expected,
         "DEPENDENCY_READBACK_MISMATCH")
    n=result["issue"]
    need(all(before[k]==target.board[k] for k in before if k not in
             {"seq","transition","project","basis","basis_updated_at","heads","pending","active","inspection_events"})
         and target.board["heads"]==before["heads"]|{n:target.board["heads"][n]}
         and target.rows==old_rows|{n:target.rows[n]}
         and all(target.inspections.get(k)==v for k,v in before["inspection_events"].items())
         and set(target.inspections)-set(before["inspection_events"])==
             {__import__("studio.inspection_flow",fromlist=["event_key"]).event_key(plan["candidate"],p)
              for p in new.workflow["perspectives"]}
         and target.outbox_status==old_outbox,"DEPENDENCY_HISTORY_READBACK")
    return result|dict(receipt_verified=True,project=new.identity,plan_sha256=expected)

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",required=True);p.add_argument("--target",required=True);p.add_argument("--review-job",required=True)
    p.add_argument("--approval-reference",required=True);p.add_argument("--apply",action="store_true")
    p.add_argument("--old-launcher-stopped",action="store_true");p.add_argument("--user-approved",action="store_true")
    p.add_argument("--expected-plan")
    a=p.parse_args();old,new=load(a.source),load(a.target)
    if not a.apply:return prepare(Queue(GitHub(False,old)),new,a.review_job,a.approval_reference)|{"published":False}
    return apply(old,new,a.review_job,a.approval_reference,a.expected_plan,
                 __import__("json").load(sys.stdin,object_pairs_hook=unique),stopped=a.old_launcher_stopped,approved=a.user_approved)
if __name__=="__main__":
    try:print(data(main()).decode())
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,OSError,RuntimeError,subprocess.SubprocessError) as e:
        print(data(dict(error=str(e),launch=False,run=False)).decode());sys.exit(2)
