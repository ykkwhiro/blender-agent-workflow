"""Decision-only human notification sidecar; never sends or changes work state."""
from __future__ import annotations
import argparse
import fcntl
import json
import os
from pathlib import Path
import re
import sys
import tempfile
from datetime import datetime, UTC
from .api import data, sha, unique, need
from .monitor import assess, Snapshot, parse_time, safe_time, fmt, seconds, RETIRED_LAUNCH_ALERTS
from .dispatch import Queue
from .project import load
from .human_signal_adapter import private_dir, safe_regular, read_private, read_envelope

VERSION = 3
DEFAULTS = dict(stall_notify_s=900, reminder_s=3600, deadline_warning_s=1800,
                signal_fresh_s=180)
RANK = {"notice": 0, "action": 1, "critical": 2}
# Mechanical diagnosis is separate from interrupting the human.
CRITICAL = {
    "RESERVATION_OVERLAP", "RESERVATION_CORRUPT", "INCONSISTENT_JOB",
    "DUPLICATE_ACTOR", "CAPACITY_EXCEEDED", "MODEL_LANE_CONFLICT",
    "WHOLE_EXCLUSIVITY_CONFLICT", "ORPHAN_INSTANCE", "ACTUAL_CAPACITY_EXCEEDED",
    "ACTUAL_WHOLE_CONFLICT", "INSTANCE_IDENTITY_MISMATCH",
    "DUPLICATE_RUNNING_ACTOR",
}
STALL = {
    "QUALITY_CAPTURE_LONG", "RUNNING_INSTANCE_MISSING",
    "TERMINAL_CALLBACK_MISSING",
    "ACTOR_HEARTBEAT_STALE", "PENDING_RECEIPT", "ISSUE_CREATION_PENDING",
    "REVIEW_WAIT_LONG", "SNAPSHOT_INVALID", "RECEIPT_INCONSISTENT",
    "CONFIG_MISMATCH", "ACTUAL_INSTANCE_UNKNOWN",
}
SIGNAL_KINDS = {
    "decision_required": "action", "missing_requirement": "action",
    "permission_block": "action", "quota_block": "action",
    "deadline": "action", "confirmed_regression": "critical",
    "safety_block": "critical", "milestone": "notice",
}
ID = re.compile(r"[a-zA-Z0-9_.:/-]{1,180}\Z")
SHA = re.compile(r"[0-9a-f]{64}\Z")
COMMIT = re.compile(r"[0-9a-f]{40}\Z")


def bounded(value, name, limit=1000):
    need(isinstance(value,str) and 0<len(value.strip())<=limit, "INVALID_"+name)
    return value.strip()


def key(value):
    need(isinstance(value,str) and ID.fullmatch(value) is not None,"INVALID_ID")
    return value


def thresholds(raw):
    need(isinstance(raw,dict) and not set(raw)-set(DEFAULTS),"INVALID_THRESHOLDS")
    for v in raw.values():
        need(type(v) is int and 1 <= v <= 31536000,"INVALID_THRESHOLD")
    return DEFAULTS | raw


def initial(project, now):
    return dict(version=VERSION, project=project.identity, repository=project.repository,
                at=fmt(now), seq=-1, incidents={}, monitor=None)


def validate_state(project, old, now):
    if old is None:
        return initial(project,now)
    need(isinstance(old,dict) and old.get("version")==VERSION and old.get("project")==project.identity
         and old.get("repository")==project.repository,"NOTIFICATION_STATE_IDENTITY")
    need(safe_time(old.get("at"),now) is not None and type(old.get("seq")) is int
         and isinstance(old.get("incidents"),dict),"NOTIFICATION_STATE_INVALID_OR_CLOCK_REVERSED")
    return old


def candidate(code, subject, severity, reason, action, evidence, ref, seq, now,
              *, category, domain, event=None, deadline=None, comparison=None):
    return dict(code=code,subject=subject,severity=severity,reason=reason,
                recommended_action=action,evidence=evidence,state_ref=ref,state_seq=seq,
                verified_at=fmt(now),category=category,domain=domain,event=event,
                deadline=deadline,comparison=comparison)


def verified_signals(project, envelope, metrics, queue, now, limits):
    """Trusted operator/endpoint observations, never Issue text or LLM guesses.

    Strictly bound to current verified state. An observation is not authority
    to perform any external action. Omission does not clear a signal.
    """
    if envelope is None:
        return {}, {}, [], set()
    need(isinstance(envelope,dict),"SIGNALS_OBJECT")
    at=safe_time(envelope.get("observed_at"),now)
    if (queue is None or at is None or seconds(now,at)>limits["signal_fresh_s"]
        or envelope.get("project")!=project.identity
        or envelope.get("state_ref")!=metrics.get("ref")
        or envelope.get("seq")!=metrics.get("seq")):
        return {},{},["signal_observation_unverified"],set()
    need(isinstance(envelope.get("records"),list),"SIGNALS_RECORDS")
    result,resolved,ignored,seen={},{},[],set()
    for s in envelope["records"]:
        need(isinstance(s,dict),"SIGNAL_RECORD")
        kind=s.get("kind"); need(kind in SIGNAL_KINDS,"SIGNAL_KIND")
        subject=key(s.get("subject")); event=key(s.get("event"))
        if kind=="milestone":
            need(COMMIT.fullmatch(event) is not None,"MILESTONE_EVENT_MUST_BE_COMMIT")
        k="signal:"+kind+":"+sha(data([subject,event]))
        need(k not in seen,"SIGNAL_DUPLICATE");seen.add(k)
        need(s.get("verified") is True,"SIGNAL_UNVERIFIED")
        source=key(s.get("source")); evidence=s.get("evidence")
        need(isinstance(evidence,dict) and evidence and isinstance(evidence.get("receipt_sha256"),str)
             and SHA.fullmatch(evidence["receipt_sha256"]),"SIGNAL_EVIDENCE_RECEIPT_REQUIRED")
        if s.get("status")=="resolved":
            resolved[k]={"source":source,"receipt":evidence,"observed_at":fmt(at)};continue
        need(s.get("status")=="active","SIGNAL_STATUS")
        reason=bounded(s.get("reason"),"REASON")
        action=bounded(s.get("human_action"),"HUMAN_ACTION")
        deadline=None; severity=SIGNAL_KINDS[kind]; comparison=None
        if kind=="deadline":
            due=parse_time(s["deadline"])
            if (due-now).total_seconds()>limits["deadline_warning_s"]:
                continue
            deadline=fmt(due)
            if due<=now:severity="critical"
        if kind=="milestone":
            # Exact durable independent pass, not worker completion or a claim
            # about a render. The host attests significance and evidence bytes.
            from .promotion import effective_basis, publishable
            basis=effective_basis(queue)
            row=queue.rows.get(subject)
            if not (publishable(queue,row) and basis==metrics["basis"]
                    and s.get("basis")==basis and event==basis["commit"] and s.get("significant") is True):
                ignored.append("milestone_not_current_reviewed:"+subject);continue
            receipt=row.get("quality_receipt")
            if project.cfg.get("quality_v1") and (
                not receipt or evidence.get("quality_receipt_sha256")!=sha(data(receipt))):
                ignored.append("milestone_quality_receipt_mismatch:"+subject);continue
            cmp=s.get("comparison")
            if cmp is not None:
                need(isinstance(cmp,dict) and isinstance(cmp.get("sha256"),str)
                     and SHA.fullmatch(cmp["sha256"]) and cmp.get("verified") is True
                     and cmp.get("basis")==basis,"MILESTONE_COMPARISON_INVALID")
                comparison={"available":True,"sha256":cmp["sha256"],
                            "reference":bounded(cmp.get("reference"),"COMPARISON_REFERENCE")}
            else:comparison={"available":False,"reason":"no_verified_comparison_artifact"}
        result[k]=candidate(kind,subject,severity,reason,action,
                            {"source":source,"receipt":evidence},metrics["ref"],metrics["seq"],at,
                            category="milestone" if kind=="milestone" else
                            "decision" if kind in ("decision_required","missing_requirement") else "blocker",
                            domain="signal",event=event,deadline=deadline,comparison=comparison)
    return result,resolved,ignored,seen


def proposal(k, episode, kind, item, now):
    # Every proposal carries the latest observation. Only equivalent content
    # at the same verified ref/receipt shares its ID; polling time alone does
    # not create a different delivery. In-flight attempts are never rewritten.
    payload=dict(incident=k,episode=episode,event=kind,notification=item)
    semantic={k:v for k,v in item.items() if k!="verified_at"}
    if item["domain"]!="signal":
        semantic["evidence"]={k:v for k,v in item["evidence"].items()
                              if not k.startswith("seconds") and k not in
                              ("heartbeat_age_s","stage_seconds","last_verified_ref")}
    if item["domain"]=="signal" and isinstance(semantic.get("evidence",{}).get("receipt"),dict):
        semantic["evidence"]=semantic["evidence"] | {"receipt":{k:v for k,v in semantic["evidence"]["receipt"].items() if k!="receipt_sha256"}}
    if kind=="resolved" and isinstance(semantic.get("evidence",{}).get("resolution"),dict):
        resolution={k:v for k,v in semantic["evidence"]["resolution"].items() if k!="observed_at"}
        if isinstance(resolution.get("receipt"),dict):
            resolution["receipt"]={k:v for k,v in resolution["receipt"].items() if k!="receipt_sha256"}
        semantic["evidence"]=semantic["evidence"] | {"resolution":resolution}
    identity=payload | {"notification":semantic}
    return payload | {"proposal_id":sha(data(identity)), "proposed_at":fmt(now)}


def evaluate(project,payload,previous=None,*,now=None,trusted_signals=None,local_host=False):
    now=now or datetime.now(UTC)
    if isinstance(now,str):now=parse_time(now)
    limits=thresholds(payload.get("thresholds",{}))
    old=validate_state(project,previous,now)
    inp=payload.get("monitor_input")
    need(isinstance(inp,dict),"MONITOR_INPUT_REQUIRED")
    need("previous" not in inp,"MONITOR_STATE_MANAGED_BY_SIDECAR")
    monitor=assess(project, inp|{"previous":old.get("monitor")},now=now,local_host=local_host)
    m=monitor["metrics"]
    snapshot_verified=m.get("snapshot_status")=="verified"
    queue=None
    if snapshot_verified:
        need(m["seq"]>=old["seq"],"STALE_STATE_SEQUENCE")
        if m["seq"]==old["seq"] and old.get("ref") is not None:
            need(m["ref"]==old["ref"],"STATE_REF_CONFLICT")
        queue=Queue(Snapshot(project,inp["snapshot"]),local_host=local_host)
    ref=m.get("ref"); seq=m.get("seq")
    source=old["incidents"]
    # Only confirmed, actionable diagnoses; a long running stage on its own,
    # repeated HOLD, blocked prerequisite, planned pause, and nominal count
    # are intentionally not human interrupts.
    desired={}
    uncertain=set(monitor.get("unverified_alert_ids",[]))
    observed=set()
    for f in monitor["findings"]:
        k="monitor:"+f["id"]
        observed.add(k)
        if f["code"] not in CRITICAL|STALL or not f["investigate"]:
            continue
        if f["code"]=="REVIEW_WAIT_LONG" and (f["evidence"].get("review_slot_used",0)>=project.capacity["review"] or f["evidence"].get("blocked")):
            continue
        if f["code"]=="ACTUAL_INSTANCE_UNKNOWN" and not inp.get("expect_runtime",False):
            continue
        if (m.get("execution_mode") in ("paused","migration","quota_wait","offline")
            and f["code"] not in CRITICAL):
            continue
        if f["code"] in CRITICAL and (f["domain"]=="runtime" and m.get("execution_quality")!="confirmed"):
            # Individually observed identity/orphan conflicts can still be proven
            # by partial records; capacity limits require complete coverage.
            if f["code"] not in {"ORPHAN_INSTANCE","INSTANCE_IDENTITY_MISMATCH","DUPLICATE_RUNNING_ACTOR"}:
                continue
        diagnostic_evidence=f["evidence"] | {"snapshot_status":m.get("snapshot_status"),"execution_quality":m.get("execution_quality"),"last_verified_ref":old.get("ref")}
        desired[k]=candidate(f["code"],f["subject"],
                             "critical" if f["code"] in CRITICAL else "action",
                             f["message"],f["recommended_action"],diagnostic_evidence,ref,seq,now,
                             category="safety" if f["code"] in CRITICAL else "stalled",
                             domain=f["domain"])
    # An authenticated explicit whole-model approval requirement is unlike
    # ordinary HOLD. Use a fixed system-generated reason, not text heuristics.
    if queue is not None:
        for n,r in queue.rows.items():
            if (r.get("state")=="held" and r.get("role")=="research"
                and r.get("reason")=="unsupported_operation_type: no parallel assignment; explicit separate whole-blend approval required"):
                k="decision:whole:"+n+":"+str(r["seq"])
                desired[k]=candidate("WHOLE_APPROVAL_REQUIRED",n,"action",
                    "The prepared operation is unsupported by the current parallel adapter.",
                    "Decide whether to authorize a separate exclusive whole-model edit or require an adapter implementation.",
                    {"issue":n,"record_seq":r["seq"],"requested_types":r.get("requested_types",[])},
                    ref,seq,now,category="decision",domain="queue")
    extra,resolved,ignored,seen=verified_signals(project,trusted_signals,m,queue,now,limits)
    if payload.get("signals") is not None:ignored.append("stdin_signals_untrusted")
    desired.update(extra)

    # A host claims an exact proposal before any outbound send. This private
    # lease is NOT a workflow reservation. An ambiguous attempt remains in
    # flight across observation loss, changes, resolution and recurrence.
    incidents={k:dict(v,attempt_history=dict(v.get("attempt_history",{}))) for k,v in source.items()}
    feedback=payload.get("feedback",[])
    need(isinstance(feedback,list),"FEEDBACK_LIST")
    # Process completed attempt receipts first. A send claim is validated
    # against the freshly recomputed proposals, not against stale state.
    claims=[]
    for a in feedback:
        need(isinstance(a,dict),"FEEDBACK_OBJECT")
        k=a.get("incident"); need(k in incidents,"FEEDBACK_UNKNOWN_INCIDENT")
        r=incidents[k];kind=a.get("kind");did=a.get("delivery_id");episode=a.get("episode")
        if kind=="attempt":
            claims.append(a);continue
        if kind=="ack":
            delivered=r["attempt_history"].get(did)
            need(delivered and delivered["episode"]==episode and delivered["kind"]=="delivered",
                 "ACK_REQUIRES_CONFIRMED_DELIVERY")
            acknowledged=delivered.get("acknowledged_at") or fmt(now)
            r["attempt_history"][did]=delivered | {"acknowledged_at":acknowledged}
            if episode==r["episode"] and did==r.get("last_delivery_id"):
                r["acknowledged_at"]=acknowledged
            continue
        # Every completed attempt is permanent and keyed by attempt ID,
        # not semantic proposal. Exact old receipt repeats are harmless even
        # if a new attempt is currently in flight.
        previous_attempt=r["attempt_history"].get(did)
        if previous_attempt is not None:
            need(kind in ("delivered","not_delivered") and
                 (episode,kind,a.get("receipt"))==(previous_attempt["episode"],
                  previous_attempt["kind"],previous_attempt["receipt"]),
                 "DELIVERY_RECEIPT_CONFLICT")
            continue
        f=r.get("inflight")
        need(f and did==f["attempt"]["delivery_id"] and episode==f["attempt"]["episode"],
             "EXACT_INFLIGHT_ATTEMPT_REQUIRED")
        if kind=="delivery_unknown":
            f=dict(f);f.update(status="unknown",updated_at=fmt(now));r["inflight"]=f
            continue
        need(kind in ("delivered","not_delivered"),"FEEDBACK_KIND")
        receipt=bounded(a.get("receipt"),"DELIVERY_RECEIPT",500)
        sent=f["attempt"]
        outcome={"episode":episode,"delivery_id":did,"proposal_id":sent["proposal_id"],
                 "generation":sent["generation"],"event":sent["event"],"kind":kind,
                 "receipt":receipt,"at":fmt(now),"acknowledged_at":None}
        r["attempt_history"][did]=outcome
        r["last_attempt_result"]=outcome
        r["inflight"]=None
        if kind=="delivered" and episode==r["episode"]:
            r.update(last_delivery_id=did,last_delivery_receipt=receipt,last_delivered_at=fmt(now),
                     delivered_severity=sent["notification"]["severity"],
                     delivered_deadline=sent["notification"].get("deadline"),
                     delivered_reason=sent["notification"]["reason"],
                     delivered_action=sent["notification"]["recommended_action"],
                     resolution_delivered=sent["event"]=="resolved",
                     acknowledged_at=None)
        # A delayed receipt for a previous episode is recorded above but
        # does not imply the new episode has been notified.
    for k,v in desired.items():
        prior=incidents.get(k)
        # Milestone commit identity is immutable. A previous confirmed
        # publication must not be duplicated; an unconfirmed attempt remains
        # separately blocked until reconciliation.
        if prior and prior.get("resolved_at") and v["category"]=="milestone" and prior.get("last_delivery_id"):
            continue
        if not prior or prior.get("resolved_at"):
            first=fmt(now)
            r=dict(episode=sha(data([project.identity,k,first, prior.get("episode") if prior else None])),
                   first_seen=first,last_seen=first,status="active",pending=None,
                   acknowledged_at=None,last_delivery_id=None,last_delivered_at=None,
                   delivered_severity=None,delivered_deadline=None,item=v,eligible=False,verified=True,
                   resolution_delivered=False,resolved_at=None,
                   inflight=prior.get("inflight") if prior else None,
                   attempt_generation=prior.get("attempt_generation",0) if prior else 0,
                   attempt_history=prior.get("attempt_history",{}) if prior else {},
                   last_attempt_result=prior.get("last_attempt_result") if prior else None)
        else:
            r=prior
            if not r.get("verified"):
                # Do not count unobserved time toward sustained stalling.
                r["first_seen"]=fmt(now)
            r.update(status="active",verified=True,last_seen=fmt(now))
        r["item"]=v
        eligible=(v["category"]!="stalled" or seconds(now,parse_time(r["first_seen"]))>=limits["stall_notify_s"])
        r["eligible"]=eligible
        # Never retain a current proposal without fresh evidence.
        r["pending"]=None
        if eligible and not r.get("inflight"):
            last=safe_time(r.get("last_delivered_at"),now)
            escalated=(r.get("delivered_severity") is not None and RANK[v["severity"]]>RANK[r["delivered_severity"]])
            deadline_changed=(last is not None and v["deadline"] is not None
                              and r.get("delivered_deadline")!=v["deadline"])
            changed=(last is not None and v["domain"]=="signal" and v["category"]!="milestone"
                     and (r.get("delivered_reason")!=v["reason"] or r.get("delivered_action")!=v["recommended_action"]))
            event=("raised" if last is None else "escalated" if escalated else
                   "deadline_changed" if deadline_changed else "updated" if changed else
                   "reminder" if v["category"]!="milestone" and not r.get("acknowledged_at")
                   and seconds(now,last)>=limits["reminder_s"] else None)
            if event:
                if escalated or deadline_changed or changed:r["acknowledged_at"]=None
                r["pending"]=proposal(k,r["episode"],event,v,now)
        incidents[k]=r

    for k,r in incidents.items():
        if k in desired:continue
        if r["item"]["code"] in RETIRED_LAUNCH_ALERTS:
            r.update(status="retired", verified=False, pending=None, eligible=False)
            continue
        domain=r["item"]["domain"]
        r["pending"]=None
        # A missing observation or a planned pause is not recovery, even
        # after a previously verified recovery whose notice was never sent.
        known=(k in resolved if domain=="signal" else snapshot_verified
               and k[8:] not in uncertain
               and (domain!="runtime" or m.get("execution_quality")=="confirmed")
               and (r["item"]["category"]!="stalled" or m.get("execution_mode") not in ("paused","migration","quota_wait","offline"))
               and (k not in observed or k.startswith("decision:")))
        if r["item"]["category"]=="milestone":
            if r.get("last_delivery_id"):
                r.update(status="resolved",verified=False,pending=None)
                r["resolved_at"]=r.get("resolved_at") or fmt(now)
            else:r.update(status="unverified",verified=False)
            continue
        if known:
            r.update(status="resolved",verified=True,resolved_at=r.get("resolved_at") or fmt(now),eligible=True)
            if r.get("last_delivery_id") and not r.get("resolution_delivered") and not r.get("inflight"):
                close=r["item"] | {"severity":"notice","reason":"Previously reported condition is resolved in a verified observation.",
                                    "recommended_action":"No new action required for this incident.",
                                    "evidence":{"previous":r["item"]["evidence"],
                                                "resolution":resolved[k] if domain=="signal" else {"source":"verified_monitor","snapshot_status":m["snapshot_status"],"execution_quality":m["execution_quality"]}},
                                    "state_ref":ref,"state_seq":seq,"verified_at":fmt(now)}
                r["pending"]=proposal(k,r["episode"],"resolved",close,now)
        else:
            r.update(status="unverified",verified=False)
    # Claim requests must match the currently verified proposal. The output
    # authorization is returned once, only after the state file is committed.
    authorized=[]
    for a in claims:
        r=incidents[a["incident"]];p=r.get("pending")
        need(not r.get("inflight") and p and a.get("episode")==p["episode"]
             and a.get("proposal_id")==p["proposal_id"],"STALE_OR_UNVERIFIED_SEND_CLAIM")
        generation=r["attempt_generation"]+1
        # Distinct, monotonic attempt identity even when semantic proposal,
        # ref, receipt and episode have not changed at all.
        did=sha(data([project.identity,a["incident"],p["episode"],p["proposal_id"],generation]))
        need(did not in r["attempt_history"],"ATTEMPT_GENERATION_REUSED")
        attempt=p | {"delivery_id":did,"generation":generation}
        r["attempt_generation"]=generation
        r["inflight"]={"attempt":attempt,"status":"attempting","claimed_at":fmt(now)}
        r["pending"]=None
        authorized.append(attempt)
    proposals=[r["pending"] for r in incidents.values() if r["verified"] and r.get("pending")
               and not r.get("inflight") and ((r["status"]=="active" and r.get("eligible"))
                    or (r["status"]=="resolved" and r["pending"]["event"]=="resolved"))]
    proposals.sort(key=lambda r:(-RANK[r["notification"]["severity"]],r["incident"]))
    result_state=dict(version=VERSION,project=project.identity,repository=project.repository,
                      at=fmt(now),seq=seq if snapshot_verified else old["seq"],
                      ref=ref if snapshot_verified else old.get("ref"),
                      incidents=incidents,monitor=monitor["state"])
    return dict(version=VERSION,at=fmt(now),project=project.identity,read_only_workflow=True,
                metrics=m,proposals=proposals,authorized_attempts=authorized,incidents=incidents,
                ignored_signals=ignored, sends_messages=False,state=result_state)


def capabilities():
    return dict(version=VERSION,entry="python -m studio.human_notify --config PROJECT.json",
                status="available",read_only_workflow=True,sends_messages=False,
                thresholds=DEFAULTS,requires=["trusted monitor input","private per-project state file",
                "trusted explicit signal adapter for human decisions/deadlines/milestones",
                "fresh semantic proposal claim, unique delivery attempt ID, and host messaging receipts"],
                unknown="missing observations do not imply recovery or confirmed operation")


def atomic(path, value):
    fd,name=tempfile.mkstemp(prefix=".notify-",dir=path.parent)
    try:
        with os.fdopen(fd,"wb") as f:
            f.write(data(value)+b"\n");f.flush();os.fsync(f.fileno())
        os.replace(name,path)
        dfd=os.open(path.parent,os.O_RDONLY);os.fsync(dfd);os.close(dfd)
    finally:
        if os.path.exists(name):os.unlink(name)


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--capabilities",action="store_true")
    p.add_argument("--config");p.add_argument("--state",help="dedicated private notification state JSON")
    p.add_argument("--now",help="test/replay clock, ISO8601")
    p.add_argument("--signals-dir",help="trusted host private evidence/receipt directory")
    a=p.parse_args()
    if a.capabilities:print(data(capabilities()).decode());return
    need(a.config and a.state,"CONFIG_AND_STATE_REQUIRED")
    project=load(a.config)
    path=Path(a.state).absolute()
    need(path.name.endswith(".human-notify.json"),"DEDICATED_STATE_FILENAME_REQUIRED")
    private_dir(path.parent)
    need(path!=Path(a.config).resolve(),"PRIVATE_STATE_PATH_REQUIRED")
    if path.exists() or path.is_symlink():safe_regular(path)
    payload=json.load(sys.stdin,object_pairs_hook=unique)
    # Unavailable/invalid explicit evidence never promotes a claim. Keep the
    # mechanical monitor alive and existing signal incidents unverified.
    signal_error=None
    try:signals=read_envelope(a.signals_dir)
    except (ValueError,OSError,TypeError,KeyError) as e:
        signals=None;signal_error=str(e)[:160]
    lock=path.with_suffix(path.suffix+".lock")
    if lock.exists() or lock.is_symlink():safe_regular(lock)
    with os.fdopen(os.open(lock,os.O_RDWR|os.O_CREAT|os.O_NOFOLLOW|os.O_NONBLOCK,0o600),"a+b") as handle:
        import stat
        st=os.fstat(handle.fileno())
        need(stat.S_ISREG(st.st_mode) and st.st_uid==os.geteuid() and not st.st_mode&0o077
             and st.st_nlink==1 and os.path.samestat(st,lock.lstat()),"PRIVATE_LOCK_REQUIRED")
        fcntl.flock(handle,fcntl.LOCK_EX)
        old=json.loads(read_private(path,limit=100_000_000),object_pairs_hook=unique) if path.exists() or path.is_symlink() else None
        report=evaluate(project,payload,old,now=a.now,trusted_signals=signals)
        if signal_error:report["ignored_signals"].append("trusted_signal_adapter_unverified:"+signal_error)
        atomic(path,report["state"])
    print(data(report).decode())


if __name__=="__main__":
    try:main()
    except (ValueError,TypeError,KeyError,OSError,AttributeError) as e:
        print(data({"error":str(e)[:300],"proposals":[],"sends_messages":False}).decode());sys.exit(2)
