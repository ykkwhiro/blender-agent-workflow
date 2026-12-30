"""Bounded, synchronous completion orchestration over the existing CAS writer.

Trusted host supplies actual terminal evidence and the worker's structured
output. No provider calls, new ledger, final adoption, or implicit retries.
"""
from datetime import datetime
import subprocess
from .api import data, need, sha
from . import durable, work_routes, hold_retry
from .dispatch import PostCommitUnknown

ACTIONS=("complete-and-dispatch","native-completion-contract")
NATIVE_FIELDS={"project","job","thread","role","row_seq","row_receipt"}
NATIVE_TERMINAL=NATIVE_FIELDS|{"turn","outcome","provider_evidence","provider_receipt","observed_at","operation","payload"}
DURABLE_KEYS={"project","actor","job","attempt","endpoint","start_receipt"}
OBS_FIELDS=DURABLE_KEYS|{"state","turn","outcome","provider_evidence","provider_receipt","observed_at"}
CB_FIELDS=DURABLE_KEYS|{"turn","provider_receipt","operation","payload"}
ERRORS=(ValueError,TypeError,KeyError,IndexError,OSError,AttributeError,RuntimeError,subprocess.TimeoutExpired)


def native_contract(q,job):
    row=q.active_rows.get(job)
    need(row and row["state"]=="running" and not durable.row_for_job(q,job),"NATIVE_RUNNING_REQUIRED")
    return {"project":q.project.identity,"job":job,"thread":row["thread"],"role":row["role"],
            "row_seq":row["seq"],"row_receipt":durable.receipt(q,row)}


def native_receipt(x):
    # The host, not the worker, attests the actual native provider turn and
    # callback bytes. Binding does NOT authenticate provider evidence itself.
    model = {"actual_model"} if "actual_model" in x else set()
    return sha(data({"kind":"native-completion-v1",**{k:x[k] for k in NATIVE_FIELDS|model|{
        "turn","outcome","provider_evidence","observed_at","operation","payload"}}}))


def policy(p,q):
    need(type(p) is dict and set(p)=={"durable_actors","native_roles","max_steps","allow_review_pass"},"COMPLETION_POLICY_FIELDS")
    actors=p["durable_actors"];roles=p["native_roles"];cfg=durable.endpoints(q.project)
    need(type(actors) is list and all(type(a) is str and a in cfg for a in actors)
         and len(actors)==len(set(actors)),"COMPLETION_DURABLE_ACTORS")
    need(type(roles) is list and all(type(r) is str and r in q.project.roles for r in roles)
         and len(roles)==len(set(roles)),"COMPLETION_NATIVE_ROLES")
    need(type(p["max_steps"]) is int and 0<=p["max_steps"]<=8 and type(p["allow_review_pass"]) is bool,"COMPLETION_POLICY")
    return p


def payload_check(operation,payload,role,p):
    need(operation in ("finish","fail") and type(payload) is dict and not ({"job","thread"}&set(payload)),"COMPLETION_CALLBACK_FIELDS")
    if role=="review" and operation=="finish" and payload.get("verdict")=="pass":
        need(p["allow_review_pass"],"COMPLETION_REVIEW_PASS_REQUIRES_OPERATOR_POLICY")


def durable_validate(q,o,c,p):
    need(type(o) is dict and set(o)==OBS_FIELDS and type(c) is dict and set(c)==CB_FIELDS,"COMPLETION_DURABLE_FIELDS")
    need(all(o[k]==c[k] for k in DURABLE_KEYS|{"turn","provider_receipt"}),"COMPLETION_CALLBACK_BINDING")
    row=durable.match(q,o)
    need(o["project"]==q.project.identity,"COMPLETION_PROJECT")
    need(o["state"] in ("terminal","not_delivered"),"COMPLETION_TERMINAL_REQUIRED")
    payload_check(c["operation"],c["payload"],row["role"],p)
    need(c["operation"]!="finish" or (o["state"],o["outcome"])==("terminal","completed"),"COMPLETION_TERMINAL_REQUIRED")
    return row


def ingress(body):
    obs=body.get("observation")
    if body.get("kind")=="native":
        return durable.terminal_ingress(body.get("terminal"))
    if type(obs) is dict and obs.get("state")=="terminal":
        return durable.terminal_ingress(obs)


def native_validate(q,x,p,arrival=None):
    need(type(x) is dict and "job" in x,"COMPLETION_NATIVE_FIELDS")
    expected=native_contract(q,x["job"])
    row=q.active_rows[x["job"]]
    model=hold_retry.request(row)
    need(set(x)==NATIVE_TERMINAL|({"actual_model"} if model else set()),"COMPLETION_NATIVE_FIELDS")
    if model:
        need(x["actual_model"]==model==hold_retry.MODEL,"COMPLETION_MODEL_MISMATCH")
    need(all(x[k]==v for k,v in expected.items()),"COMPLETION_NATIVE_STALE")
    need(durable.ident(x["turn"]) and x["outcome"] in ("completed","failed","cancelled")
         and durable.digest(x["provider_evidence"]) and x["provider_receipt"]==native_receipt(x),"COMPLETION_NATIVE_EVIDENCE")
    durable.terminal_time(x,arrival)
    need(datetime.fromisoformat(x["observed_at"])>=datetime.fromisoformat(row["at"]),"COMPLETION_NATIVE_BEFORE_ROW")
    payload_check(x["operation"],x["payload"],row["role"],p)
    need(x["operation"]!="finish" or x["outcome"]=="completed","COMPLETION_TERMINAL_REQUIRED")
    return row


def safe_result(x):
    # Intermediate claim/start proposals must never expose a launch flag or
    # a provider-consumable envelope. Only the final verified start may.
    return {k:v for k,v in x.items() if k not in ("launch","run","durable_launch","job","grant","work_assignment")}|{"launch":False,"run":False}


def execute(session,action,x):
    if action=="native-completion-contract":
        need(set(x)=={"project","job"},"COMPLETION_CONTRACT_FIELDS")
        q,_=session.snapshot();need(x["project"]==q.project.identity,"COMPLETION_PROJECT")
        return {"native_contract":native_contract(q,x["job"]),"launch":False,"run":False}
    arrival=ingress(x)
    q,tip=session.snapshot()
    return complete(session,q,tip,x,arrival=arrival)


def complete(session,q,tip,x,*,fence=None,arrival=None):
    """One authenticated callback and refill. A journalled host only reserves."""
    need(session.live and not session.research_only,"COMPLETION_REQUIRES_LIVE_PRODUCER")
    kind=x.get("kind");need(kind in ("durable","native") and set(x)==({"kind","dispatch","observation","callback"} if kind=="durable" else {"kind","dispatch","terminal"}),"COMPLETION_FIELDS")
    p=policy(x["dispatch"],q)
    # Reject stale/duplicate attempts before any write. The old completed
    # callback is not replayed and its next start is never returned again.
    if kind=="durable":
        o=x["observation"];c=x["callback"];durable_validate(q,o,c,p)
    else:
        t=x["terminal"];native_validate(q,t,p,arrival)
    if fence is not None:
        fence()
    return _chain(session,q,tip,p,kind,x,reserve_only=fence is not None,arrival=arrival)


def reserve_next(session, dispatch, expected, *, selection=None):
    """Sole host only. Reuse normal dispatch, stop before any provider intent."""
    need(session.live and not session.research_only,"COMPLETION_REQUIRES_LIVE_PRODUCER")
    q,tip=session.snapshot()
    if selection is not None and q.rev is not None and tip != expected:
        # Another worker won before our first possible write.
        return {"reason": "ticket_changed"}
    # Before the first CAS, initial inspection times are generated per read.
    # Permit only the same empty origin, never an existing or changed tip.
    if q.rev is None:
        need(expected==(q.project.identity,None,0,expected[3],tip[4]) and tip[2]==0,
             "COMPLETION_SNAPSHOT_CHANGED")
    else:
        need(tip==expected,"COMPLETION_SNAPSHOT_CHANGED")
    return _chain(session,q,tip,policy(dispatch,q),None,{},selection=selection)


def _chain(session,q,tip,p,kind,x,*,reserve_only=False,study_check=None,arrival=None,selection=None):
    project=q.project
    o,c,t=x.get("observation"),x.get("callback"),x.get("terminal")
    out={"project":project.identity,"completion_confirmed":False,"launch":False,"run":False,"steps":[]}
    phase="observation" if kind=="durable" else "callback"
    readback=[]
    def step(action,payload,**kw):
        nonlocal tip
        readback.clear()
        r=session._one(action,payload,expected=tip,readback=readback,**kw)
        tip=session.last_tip(project)
        out["steps"].append({"action":action,"result":safe_result(r)})
        return r
    def stop(reason,**kw):
        return out|{"phase":phase,"reason":reason}|kw
    try:
        if kind=="durable":
            def bind_ingress(current):
                if arrival is not None:
                    current._terminal_ingress=arrival
            step("durable-observe",o,precheck=bind_ingress)
            phase="callback"
            done=step("durable-callback",c,precheck=lambda q:durable_validate(q,o,c,p))
        elif kind in ("native","work_study"):
            def rebind(current):
                # Rebind the validated terminal on the fresh pre-CAS tip.
                need(native_contract(current,t["job"])=={k:t[k] for k in NATIVE_FIELDS},
                     "COMPLETION_NATIVE_STALE")
                if kind=="work_study":
                    need(study_check(current)==t,"WORK_STUDY_CHANGED")
                    current._work_study=t
                else:
                    current._observed_model=t.get("actual_model")
            done=step(t["operation"],t["payload"]|{"job":t["job"],"thread":t["thread"]},
                      precheck=rebind)
        if kind is not None:
            need(done.get("poll") is True and done.get("run") is False and done.get("launch") is False,"COMPLETION_CALLBACK_NOT_TERMINAL")
            out.update(completion_confirmed=True,completion=safe_result(done))
        phase="dispatch"
        for index in range(p["max_steps"]):
            if kind is not None or index:
                # Reuse only the checked post-image to plan. The actual tick
                # still reads fresh state, policy, dependencies and receipts.
                if readback and readback[0].rev==tip[1]:
                    q=readback.pop()
                else:
                    q,tip=session.snapshot(expected=tip)
            if kind is None and q.rev is None:
                tip=None
            if selection is not None and not selection.bind(q):
                return stop("ticket_changed")
            head=q.eligible[0] if q.eligible else None
            work_routes.restrict(q,p)
            status=q.status();next_=status["next"]
            if status["status"] in ("needs_repair","migration_required"):
                return stop("queue_requires_reconciliation",reconcile=True)
            route=work_routes.choose(q,next_,p) if next_ else None
            endpoint=route if route and route["mode"]=="durable" else None
            pending=q.outbox_status.get("publishing") and (q.outbox_status.get("posting") or not q.eligible or not q.board.get("outbox_prefer_claim"))
            if not pending and not next_ and head:
                return stop("next_role_has_no_authorized_endpoint",next_role=head["role"])
            if not pending and not next_ and status.get("waiting_for_work_route"):
                return stop("waiting_for_work_route",waiting_for_work_route=status["waiting_for_work_route"])
            if not pending and not next_:return stop("no_eligible_work")
            if not pending and not route:return stop("next_role_has_no_authorized_endpoint",next_role=next_["role"])
            phase="claim" if not pending else "outbox"
            def verify_choice(current):
                # Issue comments/titles can change without a state-ref CAS.
                # Re-evaluate exact scheduler and publication input before
                # making any new reservation. An unexpected role is not claimed.
                if kind is None and q.rev is None:
                    need(current.rev is None and current.board["seq"]==0
                         and current.project.identity==project.identity
                         and data(current.project.cfg)==data(project.cfg),"COMPLETION_SNAPSHOT_CHANGED")
                if selection is not None:
                    need(selection.bind(current), "COMPLETION_TICKET_CHANGED")
                work_routes.restrict(current,p)
                if not pending:
                    need(work_routes.choose(current,next_,p)==route, "COMPLETION_ROUTE_CHANGED")
                same = data(current.issues) == data(q.issues)
                if q.board["version"] == 4 and not same and not pending and next_:
                    from .ledger import inputs
                    n = next_["issue"]
                    keys = set() if next_["role"] == "inspection" else {n}
                    if next_["role"] in ("research","screen"):
                        keys = set(q.info) - q.outbox_hidden
                    same = (keys <= current.issues.keys() and
                            data(inputs(current.issues, q.board, q.project, keys)) ==
                            data(inputs(q.issues, q.board, q.project, keys)))
                need(same and current.status()["next"]==next_
                     and current.outbox_status==q.outbox_status,"COMPLETION_SCHEDULER_CHANGED")
            tick=step("tick",{},confirm_claim=True,precheck=verify_choice)
            if not tick.get("launch") and not tick.get("quality_pending"):
                if tick.get("status") in ("needs_repair","migration_required"):return stop("queue_requires_reconciliation",reconcile=True)
                # No confirmed claim; maintenance may register a finding,
                # supersede an inspection or hold a conflicted integration.
                # Stop if the transition made no progress.
                if tick.get("seq")==status["seq"]:return stop("no_progress")
                if selection is not None:
                    return stop("ticket_changed")
                phase="dispatch";continue
            phase="claim_readback"
            current,tip=session.snapshot(expected=tip);row=current.active_rows.get(tick.get("job_id"))
            need(row and row["state"]=="assigned" and row["seq"]==tick["seq"] and next_ and row["role"]==next_["role"],"COMPLETION_CLAIM_MISMATCH")
            claim={"project":project.identity,"job":row["job"],"role":row["role"],"claim_seq":row["seq"],
                   "claim_receipt":durable.receipt(current,row),"description":current.job(row) if row["role"]!="inspection" else tick["job"]}
            need(route and tick.get("work_assignment")==route and row.get("work_route")==work_routes.binding(route),
                 "COMPLETION_ROUTE_MISMATCH")
            claim["work_assignment"]=route
            out["claim"]=claim
            if row.get("quality_pending"):return stop("quality_capture_required",quality_render=True)
            if kind is None or reserve_only:return stop("awaiting_explicit_start")
            if not endpoint:
                # Native is not a one-shot provider delivery protocol. Never
                # create a running native row or return a launch on its behalf.
                return stop("native_claim_requires_explicit_start",native_claim=True)
            phase="start"
            launch=step("durable-start",{k:claim[k] for k in ("project","job","claim_seq","claim_receipt")}|{"actor":endpoint["actor"]})
            if launch.get("run") is True and launch.get("durable_launch"):
                return out|{"phase":"ready_for_host_delivery","reason":"verified_one_shot_intent","run":True,"launch":True,
                            "next_launch":launch,"provider_invoked":False}
            return stop("start_did_not_admit")
        return stop("maintenance_step_budget_exhausted" if p["max_steps"] else "dispatch_disabled")
    except PostCommitUnknown as e:
        return stop("post_cas_uncertain",reconcile=True,unknown=True,error=e.result["error"],uncertain=safe_result(e.result))
    except ERRORS as e:
        # A write may have succeeded before a transport/receipt error. Never
        # issue another mutation in this chain, nor return a partial launch.
        return stop("phase_failed",reconcile=True,error=str(e))
