"""Same-ref, drained additive resource/capacity migration; plan-only by default.

Only the trusted operator's complete config is accepted. No ticket content
creates configuration. Existing jobs, comments and basis are never rewritten.
"""
import argparse,re,subprocess,sys,tempfile
from copy import deepcopy
from pathlib import Path
from types import SimpleNamespace
from . import same_ref
from .api import data,need,sha,jsonfile
from .dispatch import Queue
from .durable import migration_config,migration_records,verify_migration_history
from .issue_store import GitHub
from .project import load
from .inspection_flow import markers
from .quality import policy,check_reference
from adapters.blender_blocks import TYPES
from adapters.dynamic_vertices import upgraded_policy

BOARD_FIELDS={same_ref.FIELD,"basis_review_v1","version","project","seq","active","heads","pending","basis",
              "transition","inspection_events","outbox_prefer_claim","protected","basis_updated_at","durable_runtime_v1","migration_origin_v1"}
from adapters.legacy_curve_points import TYPE as LEGACY_CURVE_POINT
NEW_TYPES=TYPES|{"object_transform","color",LEGACY_CURVE_POINT}

def validate_pair(old,new):
    need(new.component and old.identity!=new.identity,"ADDITIVE_IDENTITY_FENCE")
    expected=deepcopy(old.cfg)
    a,b=old.model,new.model
    if old.component:
        need(a.get("strategy")==b.get("strategy"),"ADDITIVE_STRATEGY")
        old_resources=a["resources"]
        added=set(b["resources"])-set(old_resources)
        for k,v in old_resources.items():
            w=b["resources"].get(k)
            if w==v:continue
            need(v["type"]==LEGACY_CURVE_POINT and "read_resources" not in v and "read_meshes" not in v and type(w) is dict and "read_resources" in w
                 and w==dict(v,read_resources=w["read_resources"],**({"read_meshes":w["read_meshes"]} if "read_meshes" in w else {})),"RESOURCE_CHANGED")
            expected["model"]["resources"][k]=w
        need(all(new.scopes.get(k)==v for k,v in old.scopes.items()),"SCOPE_CHANGED")
        fresh=set(new.scopes)-set(old.scopes)
        need(all(set(new.scopes[k]).issubset(added) for k in fresh),"NEW_SCOPE_ONLY")
        need(set().union(*(set(new.scopes[k]) for k in fresh))==added,"RESOURCE_SCOPE_MISMATCH")
        for k in added:expected["model"]["resources"][k]=b["resources"][k]
        for k in fresh:expected["scopes"][k]=new.scopes[k]
        for k in old.scopes:
            need(set(old.resources_for([k]))<=set(new.resources_for([k])),"EXISTING_LOCK_REMOVED")
    else:
        # Old logical whole-model scopes are not typed resource selectors.
        # Historical rows remain intact; their old untyped ready plans will
        # go through discovery/research again on the hybrid dispatcher.
        need(new.hybrid and a.get("strategy","whole_blend")=="whole_blend","WHOLE_TO_HYBRID_ONLY")
        need(not a.get("resources") and not a.get("geometry_v1") and not a.get("dynamic_v1"),"WHOLE_UNEXPECTED_ADAPTER")
        added=set(b["resources"]);expected["model"].update(strategy="typed_exclusive_v1",resources=b["resources"])
        expected["scopes"]=new.scopes;expected["v2_compatible"]=False
    need(all(b["resources"][k]["type"] in NEW_TYPES for k in added),"UNSUPPORTED_ADDED_RESOURCE")
    # No existing dynamic mesh selector or safety limit may be changed.
    if "dynamic_v1" in b:
        x,y=a.get("dynamic_v1"),b["dynamic_v1"]
        if x is not None:
            need(all(y["meshes"].get(k)==v for k,v in x["meshes"].items()),"DYNAMIC_MESH_CHANGED")
            opts=deepcopy(x);opts["meshes"]=y["meshes"]
            need(opts==y or upgraded_policy(opts,y),"DYNAMIC_POLICY_CHANGED")
        expected["model"]["dynamic_v1"]=y
    # Existing guarded geometry mask can be re-pinned on the unchanged basis
    # after source verification; origin, topology and regions never change.
    if "geometry_v1" in a:
        need("geometry_v1" in b,"GEOMETRY_REMOVED")
        expected["model"]["geometry_v1"]["protected"]=b["geometry_v1"]["protected"]
    need(old.roles==new.roles and all(new.capacity[k]>=v for k,v in old.capacity.items()),"CAPACITY_NOT_ADDITIVE")
    need(new.worker_ids[:len(old.worker_ids)]==old.worker_ids,"WORKER_IDENTITIES_CHANGED")
    need(new.total_limit>=old.total_limit and new.ready_backlog>=old.ready_backlog,"CAPACITY_NOT_ADDITIVE")
    for k in ("capacity","worker_ids","total_limit","ready_backlog"):expected[k]=new.cfg[k]
    migration_config(old,new,expected)
    need(data(expected)==data(new.cfg),"NON_ADDITIVE_CONFIG")
    return sorted(added)

def verified_outbox(q):
    # The live dispatcher summarizes publishing events only. A migration must
    # validate ALL events, including a corrupt terminal event hiding an
    # unresolved POST. Terminal history is never inferred to be safe.
    out=q.outbox_status
    need(not out.get("posting") and not out.get("hard_block") and not out.get("unregistered") and not q.outbox_hidden,"DRAIN_OUTBOX_RECONCILE")
    ids=set();registered=set();count={"waiting":0,"created":0}
    for r in q.inspections.values():
        event_state=r["state"];findings=r["findings"]
        need(type(findings) is list and all(type(f) is dict for f in findings),"OUTBOX_FINDINGS")
        need(not any(f.get("state")=="posting" for f in findings),"DRAIN_OUTBOX_RECONCILE")
        need(event_state not in {"assigned","running"},"DRAIN_INSPECTIONS")
        if event_state in {"waiting","held"}:
            # Waiting and held (released/failed before finish) never have
            # findings in the canonical inspection state machine.
            need(not findings,"INSPECTION_FINDINGS_STATE")
            continue
        need(event_state in {"publishing","complete"},"INSPECTION_FINDINGS_STATE")
        need(event_state!="publishing" or findings,"OUTBOX_FINDINGS")
        for f in findings:
            state=f.get("state");fid=f.get("id")
            need(type(fid) is str and re.fullmatch("[a-f0-9]{64}",fid) and fid not in ids,"OUTBOX_FINDING_ID")
            ids.add(fid)
            marker="<!-- workflow-finding:"+fid+" -->"
            if event_state=="complete":
                # Completed events compact their durable receipt to these
                # exact three fields. No queued/unrecognized/hidden intent.
                need(state=="created" and set(f)=={"id","issue","state"},"COMPLETE_FINDING_SCHEMA")
            else:
                need(state in count,"OUTBOX_FINDING_STATE")
                count[state]+=1
                need(set(f)==({"id","title","body","marker","state"}|({"issue"} if state=="created" else set())),"OUTBOX_FINDING_SCHEMA")
                need(type(f["title"]) is str and type(f["body"]) is str and f["marker"]==marker,"OUTBOX_MARKER")
                m=re.fullmatch(r"状態：問題発見\n## 問題点\n([\s\S]+?)\n## リファレンス\n([\s\S]+?)\n## 方針\n"+re.escape(marker),f["body"])
                need(m and sha(data([r["event"],f["title"],m[1],m[2]]))==fid,"OUTBOX_CONTENT_ID")
            hits=markers(q,f)
            if state=="waiting":
                need(not hits,"OUTBOX_WAITING_MARKER_EXISTS")
            else:
                n=f.get("issue")
                need(type(n) is str and re.fullmatch("[0-9]+",n) and n not in registered,"OUTBOX_CREATED_ISSUE_ID")
                registered.add(n)
                need(len(hits)==1 and hits[0][0]==n and hits[0][1]["user"]["login"]==q.project.owner
                     and n in q.board["heads"] and n in q.rows,"OUTBOX_CREATED_RECEIPT")
    need(all(count[k]==out.get(k,0) for k in count),"OUTBOX_COUNT_MISMATCH")
    return count

def checked(project,rev,board,issues):
    need(re.fullmatch("[a-f0-9]{40}",rev or "") and board["version"]==3 and board["project"]==project.identity,"WRONG_STATE")
    need(set(board)<=BOARD_FIELDS,"UNKNOWN_BOARD_FIELDS_DRAIN_REQUIRED")
    need(type(board["seq"]) is int and board["seq"]>=0 and board["active"]=={},"DRAIN_ACTIVE")
    from .basis import ModelBasis
    q=Queue(SimpleNamespace(project=project,model=ModelBasis(project),snapshot=lambda:(rev,board,issues)))
    need(not q.pending_promotion,"PROMOTION_RECONCILE_REQUIRED")
    need(not q.missing,"MISSING_RECEIPT")
    # Current authoritative heads only, not historical prior comments. The
    # async controller does not persist positive capture-stop provenance in
    # a held head; a quality_pending key must therefore be reconciled before
    # migration, even on a terminal/held row.
    need(all("quality_pending" not in r for r in [*q.rows.values(),*q.inspections.values()]),"DRAIN_QUALITY_PENDING")
    need(not q.active_rows and not q.reserved and all(r["state"] in {"discovered","screened","ready","reviewed","held","duplicate"} for r in q.rows.values()),"DRAIN_ACTIVE_REVIEW_QUALITY")
    for n,h in board["heads"].items():
        links=[c for c in issues[n]["notes"] if (c.get("user") or {}).get("login")==project.owner and sha(c["body"].encode())==h]
        need(len(links)==1 and q.rows[n]["seq"]<=board["seq"],"INVALID_RECEIPT")
    p=board["pending"]
    need(p is None or board["heads"].get(p["issue"])==sha(p["body"].encode()),"PENDING_MISMATCH")
    verified_outbox(q)
    return q

def prepare(old,new,rev,board,issues):
    added=validate_pair(old,new)
    source=checked(old,rev,board,issues)
    if not old.component:
        need(all(r["state"]!="ready" or not r.get("requested_types") for r in source.rows.values()),"WHOLE_READY_REVALIDATION_REQUIRED")
    if new.model.get("dynamic_v1",{}).get("local_color_locks") and not old.model.get("dynamic_v1",{}).get("local_color_locks"):
        meshes=new.model["dynamic_v1"]["meshes"]
        replan=[]
        for n,r in source.rows.items():
            if r.get("state")!="ready":continue
            request=r.get("dynamic",{}).get("request",{})
            resources=old.model.get("resources",{})
            scopes=r.get("scope",[])
            if request.get("type")=="color" or any(resources[k]["type"]=="color" and resources[k]["data"] in meshes
                    for scope in scopes for k in old.scopes.get(scope,[]) if k in resources):replan.append(n)
        need(not replan,"DRAIN_LOCAL_COLOR_REPLAN_REQUIRED "+",".join(sorted(replan,key=int)))
    after=deepcopy(board)
    after.update(project=new.identity,seq=board["seq"]+1,transition=sha(data(["additive-v1",rev,new.identity,board["seq"]]))[:32])
    if "geometry_v1" in new.model:after["protected"]=new.model["geometry_v1"]["protected"]
    same_ref.bind(old,new,rev,board,after,issues,"additive-v1")
    history_hash=migration_records(board,after)
    target=checked(new,rev,after,issues)
    need(target.rows==source.rows and source.info==target.info and source.inspections==target.inspections
         and source.outbox_status==target.outbox_status,"MIGRATION_RECORD_MISMATCH")
    # Explicitly account for the old untyped ready work that is now eligible
    # for fresh analysis, not a silently valid typed reservation.
    revalidate=sorted(n for n,r in source.rows.items() if not old.component and r["state"]=="ready")
    need(all(not any(x["issue"]==n and x["role"]=="worker" for x in target.options) for n in revalidate),"OLD_READY_WORKER")
    plan=dict(expected_ref=rev,source_seq=board["seq"],target_seq=after["seq"],
              source_identity=old.identity,target_identity=new.identity,
              source_config=sha(data(old.cfg)),target_config=sha(data(new.cfg)),basis=board["basis"],
              heads_sha256=sha(data(board["heads"])),records_sha256=sha(data(source.rows)),
              pending_sha256=sha(data(board["pending"])),inspection_sha256=sha(data(source.inspections)),
              durable_history_sha256=history_hash,source_board_sha256=sha(data(board)),issues_sha256=sha(data(issues)),discovery_sha256=sha(data(source.info)),
              outbox=verified_outbox(source),capacity=new.capacity,worker_ids=new.worker_ids,
              total_limit=new.total_limit,ready_backlog=new.ready_backlog,added_resources=added,
              revalidate_ready=revalidate,board_sha256=sha(data(after)),receipts_verified=len(source.rows))
    upgrades=sorted(k for k,v in old.model.get("resources",{}).items() if v!=new.model.get("resources",{}).get(k)) if old.component else []
    if upgrades:plan["legacy_read_upgrades"]=upgrades
    return after,plan

def target_probe(project,model,basis,added):
    # Real Blender verifies selectors and actual dependency closure, including
    # unsupported coordinate attributes and all declared dynamic topology.
    model.verify_file(basis)
    with tempfile.TemporaryDirectory() as tmp:
        p=Path(tmp);req=p/"request.json";out=p/"receipt.json"
        req.write_bytes(data(dict(resources=project.model["resources"],added=added,dynamic=project.model.get("dynamic_v1"),receipt=str(out))))
        runner=Path(__file__).resolve().parents[1]/"adapters"/"additive_prepare_runner.py"
        result=subprocess.run(["blender","-b","-t","2","--disable-autoexec",str(model.path(basis)),"--python-exit-code","2","-P",str(runner),"--",str(req)],capture_output=True,text=True,timeout=240)
        need(result.returncode==0 and out.is_file(),"ADDITIVE_PREFLIGHT_FAILED "+(result.stderr or result.stdout)[-1500:])
        model.verify_file(basis)
        return jsonfile(out)

def migrate(old,new,reader,writer=None,*,stopped=False,expected=None):
    if writer is not None:need(stopped and expected,"PAUSE_AND_PIN_REQUIRED")
    snap=reader.snapshot()
    verify_migration_history(reader,snap,audit_legacy=old.workflow)
    after,plan=prepare(old,new,*snap);basis=after["basis"]
    old_q=checked(old,*snap);reader.model.verify_source(reader.api,basis)
    # Every unprocessed inspection retains its original basis and identity.
    for e in old_q.inspections.values():
        if e["state"] in {"waiting","publishing"} and e["basis"]!=basis:
            reader.model.verify_source(reader.api,e["basis"])
    for c in policy(new)["conditions"] if new.cfg.get("quality_v1") else []:check_reference(c)
    old_state=None
    if old.component:
        if "geometry_v1" in old.model:reader.model.protected=snap[1].get("protected",old.model["geometry_v1"]["protected"])
        old_state=reader.delta().run(basis)
    probe=GitHub(False,new)
    probe.model.verify_source(probe.api,basis)
    if "geometry_v1" in new.model:probe.model.protected=after["protected"]
    delta=probe.delta();new_state=delta.run(basis)
    if old_state is not None:need(all(new_state.get(k)==v for k,v in old_state.items()),"EXISTING_SELECTOR_STATE_CHANGED")
    plan["preflight"]=delta.preflight(basis)
    plan["selector_probe"]=target_probe(new,probe.model,basis,plan["added_resources"]+plan.get("legacy_read_upgrades",[]))
    for r in old_q.rows.values():
        if old.component and r["state"]=="ready" and r.get("dynamic") and r.get("basis")==basis:
            probe.dynamic().validate_plan(r["dynamic"],basis)
    plan["plan_sha256"]=sha(data(plan))
    if writer is None:return plan|{"published":False}
    need(stopped and expected==plan["plan_sha256"],"PAUSE_AND_PIN_REQUIRED")
    writer.authorize();need(reader.snapshot()==snap,"SOURCE_CHANGED")
    writer.model.verify_source(writer.api,basis)
    for e in old_q.inspections.values():
        if e["state"] in {"waiting","publishing"} and e["basis"]!=basis:
            writer.model.verify_source(writer.api,e["basis"])
    same_ref.preflight(new,after)
    try:
        tip=writer.commit(snap[0],after)
        rev,board,issues=writer.snapshot()
        need(rev!=snap[0] and board==after and issues==snap[2],"READBACK_MISMATCH")
        q=checked(new,rev,board,issues)
        need(q.rows==old_q.rows and q.inspections==old_q.inspections,"RECORD_MISMATCH")
        same_ref.seal(old,new,writer,snap,tip,(rev,board,issues),plan,expected)
        return plan|{"published":True,"receipt_verified":True,"published_ref":rev}
    except Exception as e:raise RuntimeError("UNCERTAIN_PUBLICATION_CHECK_REF_BEFORE_RETRY") from e

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",required=True);p.add_argument("--target",required=True)
    p.add_argument("--publish",action="store_true");p.add_argument("--old-launcher-stopped",action="store_true");p.add_argument("--expected-plan")
    a=p.parse_args();old,new=load(a.source),load(a.target)
    return migrate(old,new,GitHub(False,old),GitHub(True,new) if a.publish else None,stopped=a.old_launcher_stopped,expected=a.expected_plan)
if __name__=="__main__":
    try:print(data(main()).decode())
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,RuntimeError,OSError,subprocess.SubprocessError) as e:
        print(data(dict(error=str(e),published=None if isinstance(e,RuntimeError) else False,launch=False,run=False)).decode());sys.exit(2)
