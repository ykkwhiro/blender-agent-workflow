"""Read-only planning within a worker job; only a confirmed reservation grants edit rights.

This contract deliberately uses the existing worker capacity and ticket, basis,
reservation, review and quality machinery. It adds no implicit whole fallback.
"""
from .api import need,sha,data
from . import research_guard,screen_retry
from .issue_refs import extract, AmbiguousIssueReference
from .intake import text
from .issue_store import decode
from adapters import dynamic_vertices as dynamic
import secrets


def planning(r):
    return r.get("planning") is True


def types(project):
    if not project.component:
        return ["whole_blend"]
    out={s["type"] for s in project.model["resources"].values()}
    if project.model.get("dynamic_v1"):
        out|={"mesh_vertex","shape_key"}
        if project.model["dynamic_v1"].get("allow_color"):out.add("color")
    return sorted(out)


def contract(q,r,out):
    p=q.project
    out.update(planning=True,allow_edit=False,scope=[],resources=[],branch=None,
               strategy="read_only_planning_v1",exclusive=False,
               supported_operation_types=types(p),
               prepare_action="prepare-worker",
               prepare_fields=["job","thread","expected_seq","basis","comparison","reference","method","scope","operation_types"],
               finish_fields=["verdict","reason","expected_seq","basis","comparison"],
               planning_verdicts=["research","hold"],
               basis=r["basis"],comparison=r["comparison"],expected_seq=r.get("seq"),
               screen_match=r.get("match"),screen_related=r.get("related"),
               planning_dependencies=r.get("planning_dependencies",{}).get("ids",[]),
               consulted_issues="Declare Issue IDs actually consulted beyond this ticket; undeclared references outside captured dependencies require revalidation.",
               whole_blend_requires_separate_approval=p.component)
    if p.model.get("dynamic_v1"):
        out["allowed_scopes"].append(dynamic.SCOPE)
        out["dynamic_request_contract"]=dynamic.contract(p) | {"vertex_request":"required on prepare-worker"}
    return out


def screen_valid(q,r):
    proof=r.get("screening")
    return (r.get("screen_actor") and r.get("screen_source")==r["source"]
            and r.get("match") in ("new","recurrence") and isinstance(proof,dict)
            and proof.get("source") in ("screen", "initial_research_v1") and proof.get("actor")==r["screen_actor"])


def canonical_signature(q,n):
    d=q.info[n]
    return sha(data([d["title"],d["problem"],d["reference"]]))


def canonical_valid(q,r):
    if not screen_valid(q,r) or not screen_retry.canonical(q,r["issue"],r):return False
    target=research_guard.number(q.project,r.get("related"))
    if r["match"]=="recurrence":
        return bool(target and target in q.info and target not in q.outbox_hidden
                    and q.rows.get(target,{}).get("state")!="duplicate"
                    and (not r.get("screen_target_signature") or r["screen_target_signature"]==canonical_signature(q,target)))
    return r.get("related") is None


def screen_signature(q,n,proof):
    h=proof["screen_retry_proof"]["receipt_sha256"]
    found=[decode(c["body"],q.project) for c in q.issues[n]["notes"]
           if (c.get("user") or {}).get("login")==q.project.owner and sha(c["body"].encode())==h]
    found.extend(decode(body, q.project) for key, body in screen_retry.ledger_bodies(q, n) if key == h)
    need(len(found)==1,"DIRECT_SCREEN_SIGNATURE_RECEIPT")
    return found[0].get("screen_target_signature")


def proof_valid(q,r):
    try:
        return (canonical_valid(q,r) and isinstance(r.get("screen_retry_proof"),dict)
                and screen_retry.cached_valid(q,r["issue"],r) and screen_retry.usable(q,r["issue"],r)
                and r.get("screen_target_signature")==screen_signature(q,r["issue"],r))
    except (ValueError,KeyError,TypeError,AttributeError):return False


def dependency_snapshot(q,r):
    # Unlike research, no ranked candidate list is presented to the direct
    # planner. Its real inputs are the target, referenced/linked tickets,
    # duplicate findings and canonical relation; do not invalidate on an
    # unrelated job's state transition. Reuse the proven parser + closure.
    cohort=r["comparison_issues"]
    comp=q.research(r["issue"],cohort)[2]
    try:
        rows,edges=research_guard.snapshot(q,r["issue"],cohort,comp)
        roots={r["issue"]}
        roots.update(research_guard.planning_links(q,r,known=research_guard.visible(q)))
        target=research_guard.number(q.project,r.get("related"))
        if target:roots.add(target)
        deps=research_guard.closure(roots,edges)
        if len(deps)>research_guard.MAX_ENTRIES:raise ValueError("PLANNING_DEPENDENCIES_OVERSIZE")
        entries={k:sha(data(rows.get(k))) for k in sorted(deps,key=int)}
        return {"ids":sorted(deps,key=int),"entries":entries,"mode":"linked"}
    except (KeyError,TypeError,ValueError,AttributeError,AmbiguousIssueReference):
        # Ambiguous/foreign reference parsing is never an excuse to loosen
        # checks: conservatively require the original complete comparison.
        # With any ambiguous source, we cannot prove which new links were
        # discarded by the parser. Hash every currently visible Issue, even
        # those outside the frozen cohort. Only the subject's own expected
        # planning/ready lifecycle is normalized. Linked mode above continues
        # to ignore provably unrelated activity.
        visible=research_guard.visible(q);entries={}
        for n in sorted(visible,key=int):
            row=q.rows.get(n,{})
            fields=("match","related","screen_source","screening","screen_target_signature") if n==r["issue"] else research_guard.SEMANTIC+("screen_target_signature",)
            semantic={k:row.get(k) for k in fields} if n==r["issue"] else {k:row[k] for k in fields if k in row}
            entries[n]={"source":q.info[n]["source"],"blocked":q.info[n]["blocked"],
                        "semantic":sha(data(semantic)),"state":"subject" if n==r["issue"] else row.get("state","untracked")}
        return {"ids":[r["issue"]],"mode":"strict","hash":sha(data([comp["snapshot"],entries]))}


def start_valid(q,r):
    return proof_valid(q,r) and r.get("planning_dependencies")==dependency_snapshot(q,r)


def dependencies_current(q, r):
    from .plan_inputs import current
    return current(q,r)


def ready_valid(q,r):
    return r.get("planning_basis")==r.get("basis")==q.basis and start_valid(q,r)


def validate_footprint(q,r):
    p=q.project
    need(ready_valid(q,r),"STALE_DIRECT_WORKER_PLAN")
    requested=r.get("requested_types")
    need(type(requested) is list and requested and all(type(t) is str and t in types(p) for t in requested)
         and len(set(requested))==len(requested),"PLANNING_UNSUPPORTED_OPERATION")
    if p.component:
        if r.get("dynamic"):
            need(r["scope"]==[dynamic.SCOPE] and requested==[r["dynamic"]["request"]["type"]],"DYNAMIC_OPERATION_TYPE")
            need(q.dyn().prepare(q.basis,r["dynamic"]["request"])==r["dynamic"],"DYNAMIC_PLAN_STALE")
        else:
            need(not p.whole(r["scope"]),"PLANNING_WHOLE_REQUIRES_SEPARATE_APPROVAL")
            scope=p.scopes_list(r["scope"])
            supported={p.model["resources"][k]["type"] for s in scope for k in p.scopes[s]}
            need(scope==r["scope"] and set(requested)<=supported,"PLANNING_OPERATION_NOT_SUPPORTED_IN_SCOPE")
    else:need(requested==["whole_blend"] and p.scopes_list(r["scope"])==r["scope"],"PLANNING_OPERATION_NOT_SUPPORTED_IN_SCOPE")


def stale(q,r,why):
    invalid=not canonical_valid(q,r)
    r.update(planning=False,reason=why)
    if invalid:
        # Keep old proof in immutable history, never as active authorization.
        for k in (*screen_retry.FIELDS,"screen_retry_proof","screen_subject_sha256","screen_target_signature"):
            r.pop(k,None)
        r["screen_revalidate_required"]=True
    return q.end(r,"discovered" if invalid else "screened","stale_planning")


def consulted_valid(q,r,x):
    snapshot=r["planning_dependencies"]
    declared=x.get("consulted_issues",[])
    need(type(declared) is list and all(type(n) is str and n.isdigit() and n in q.info for n in declared)
         and len(set(declared))==len(declared),"PLANNING_CONSULTED_ISSUES")
    try:refs=extract(q.project,x.get("reference",""),x.get("method",""),x.get("reason",""),known=research_guard.visible(q))
    except (KeyError,TypeError,ValueError,AmbiguousIssueReference):
        raise ValueError("PLANNING_UNVERIFIED_DEPENDENCY")
    need(refs<=research_guard.visible(q),"PLANNING_UNVERIFIED_DEPENDENCY")
    if snapshot["mode"]=="strict":
        need(not declared and refs<={r["issue"]},"PLANNING_UNVERIFIED_DEPENDENCY")
    else:need((set(declared)|refs)<=set(snapshot["ids"]),"PLANNING_UNCAPTURED_DEPENDENCY")


def authenticate(q,r,x):
    need(q.project.cfg.get("direct_worker_v1") and planning(r) and r["role"]=="worker", "PLANNING_REQUIRED")
    need(type(x.get("expected_seq")) is int and x["expected_seq"]==r["seq"],"STALE_PLANNING_SEQ")
    need(x.get("basis")==r["basis"] and x.get("comparison")==r["comparison"],"STALE_PLANNING_INPUT")
    need(screen_valid(q,r),"SCREEN_REQUIRED")
    need("grant" not in x,"PLANNING_HAS_NO_GRANT")


def finish(q,r,x):
    need(set(x)=={"job","thread","expected_seq","basis","comparison","verdict","reason"},"PLANNING_FINISH_FIELDS")
    authenticate(q,r,x)
    need(x["verdict"] in ("research","hold"),"PLANNING_VERDICT")
    if r["basis"]!=q.basis or not start_valid(q,r):
        return stale(q,r,"Planning input changed; repeat on current basis.")
    r.update(planning=False,planned_by=r["thread"],reason=text(x["reason"]))
    if x["verdict"]=="research":
        r["research_required"]=True
        return q.end(r,"research_wait","worker_research")
    return q.end(r,"held","planning_hold")


def prepare(q,r,a,x):
    required={"job","thread","expected_seq","basis","comparison","reference","method","scope","operation_types"}
    need(required<=set(x)<=required|{"vertex_request","consulted_issues"},"PLANNING_PREPARE_FIELDS")
    authenticate(q,r,x)
    need(not q.outbox_status.get("hard_block") and not q.outbox_status.get("posting")
         and not q.outbox_status.get("completed_unregistered")
         and not any(f.get("state")=="posting" for e in q.inspections.values() for f in e["findings"]),"OUTBOX_PENDING")
    if r["basis"]!=q.basis or not start_valid(q,r):
        return stale(q,r,"Planning basis/related dependencies changed; repeat on current basis.")
    consulted_valid(q,r,x)
    p=q.project
    reference,method=text(x["reference"]),text(x["method"])
    requested=x["operation_types"]
    need(not p.whole(x["scope"]),"PLANNING_WHOLE_REQUIRES_SEPARATE_APPROVAL")
    need(type(requested) is list and bool(requested) and all(type(t) is str and t in types(p) for t in requested)
         and len(set(requested))==len(requested),"PLANNING_UNSUPPORTED_OPERATION")
    # A component worker cannot auto-escalate an unregistered edit into a
    # whole-model transaction. Explicit whole approval remains the existing
    # separate specialized research route. Whole-only projects use their
    # configured scopes and already-exclusive model lane, not a fallback.
    draft=dict(r,plan={"reference":reference,"method":method}, requested_types=sorted(requested),
               planned_by=r["thread"],planning=False,planning_basis=r["basis"],planning_comparison=r["comparison"])
    if p.component:
        q.store.delta().preflight(q.basis)
        if x["scope"]==[dynamic.SCOPE]:
            need("vertex_request" in x,"DYNAMIC_VERTEX_REQUEST_REQUIRED")
            req=dynamic.request(p,x["vertex_request"])
            need(requested==[req["type"]],"DYNAMIC_OPERATION_TYPE")
            draft.update(scope=[dynamic.SCOPE],dynamic=q.dyn().prepare(q.basis,req))
        else:
            need("vertex_request" not in x,"DYNAMIC_SCOPE_REQUIRED")
            scope=p.scopes_list(x["scope"])
            supported={p.model["resources"][k]["type"] for s in scope for k in p.scopes[s]}
            need(set(requested)<=supported,"PLANNING_OPERATION_NOT_SUPPORTED_IN_SCOPE")
            draft["scope"]=scope
        draft["resources"]=q.row_recorded(draft)
        if q.conflict(q.row_locks(draft),ignore=r["issue"]):
            r.update(draft,reason="Reservation conflict; ready for safe reassignment after conflicting edit releases.")
            return q.end(r,"ready","planning_wait")
        grant=secrets.token_hex(16)
    else:
        need(requested==["whole_blend"] and "vertex_request" not in x,"PLANNING_OPERATION_NOT_SUPPORTED_IN_SCOPE")
        draft["scope"]=p.scopes_list(x["scope"])
        from .dispatch import reserve
        grant=reserve(draft,p)
    # Only this same CAS records the grant, the preparation and the scoped
    # running state. The verified controller checks receipt+source readback.
    r.update(draft);a["grant"]=grant
    return q.save(r,"worker_prepared",{"grant":grant,"scope":r["scope"],"edit_ready":True,"job":q.job(r)})
