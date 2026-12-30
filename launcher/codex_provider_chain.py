"""Trusted host glue: verified start -> provider -> complete-and-dispatch.

The caller owns the producer session and an authorized, project-specific
workspace preparation adapter. No untrusted worker can call the producer.
"""
from pathlib import Path
import json
from studio.api import data,sha,need,unique
from studio.durable import provider_receipt
from .codex_provider import run,private_dir,private_read,read_json,config,BIND,digest,HEX32,RPCError,OUTCOME,binding_from_start,ProducerAuthorizationError,ROLES,strict_json,ProviderRunFailure


def checked_completion(c,report,*,fixture=False):
    """Re-read immutable provider evidence and raw callback before mutation."""
    need((c["mode"]=="fixture")==fixture and report.get("kind")=="result" and report.get("provider_mode")==c["mode"],"PROVIDER_RESULT_MODE")
    b=report["binding"]
    need(isinstance(b,dict) and HEX32.fullmatch(b.get("attempt","")) and b.get("project")==c["project"]
         and b.get("actor")==c["actor"] and b.get("endpoint")==c["endpoint"],"PROVIDER_RESULT_BINDING")
    root=private_dir(c["spool_root"])
    folder=private_dir(root/b["attempt"]);need(str(folder)==report["spool"],"PROVIDER_RESULT_SPOOL")
    stored=read_json(folder/"result.json");need(data(stored)==data(report),"PROVIDER_RESULT_CHANGED")
    meta=read_json(folder/"attempt.json");need(meta["binding"]==b and meta["mode"]==c["mode"],"PROVIDER_RESULT_BINDING")
    obs=report.get("observation");cb=report.get("callback")
    need(isinstance(obs,dict) and isinstance(cb,dict)
         and all(obs.get(k)==cb.get(k)==b[k] for k in BIND)
         and obs["turn"]==cb["turn"] and obs["provider_receipt"]==cb["provider_receipt"]
         and obs["state"] in ("terminal","not_delivered"),"PROVIDER_COMPLETION_UNCONFIRMED")
    sent=obs["state"]=="terminal"
    need(report.get("provider_invoked") is sent and report.get("turn_start_sent_or_possible") is sent
         and report.get("terminal_observed") is sent,"PROVIDER_COMPLETION_INVOCATION_CONFLICT")
    h=obs["provider_evidence"];need(digest(h) and obs["provider_receipt"]==provider_receipt(b,obs["state"],obs["turn"],obs["outcome"],h),
                                   "PROVIDER_COMPLETION_RECEIPT")
    matches=[]
    for f in sorted(folder.glob("observation-*.json")):
        raw=private_read(f,8*1024*1024)
        if sha(raw)==h:matches.append(strict_json(raw))
    need(len(matches)==1,"PROVIDER_COMPLETION_EVIDENCE_MISSING")
    e=matches[0]
    import base64
    frame=base64.b64decode(e["provider_frame_b64"],validate=True)
    need(e["binding"]==b and e["state"]==obs["state"] and e["outcome"]==obs["outcome"]
         and e["observed_at"]==obs["observed_at"] and e["turn"]==obs["turn"]
         and sha(frame)==e["provider_frame_sha256"],"PROVIDER_COMPLETION_EVIDENCE_MISMATCH")
    # Evidence must be the provider's actual matching terminal frame,
    # or an exact local pre-send proof; not a worker-authored status.
    raw_event=strict_json(frame)
    if obs["state"]=="terminal":
        p=raw_event.get("params") or {};t=p.get("turn") or {}
        need(raw_event.get("method")=="turn/completed" and p.get("threadId")==report["thread"]
             and t.get("id")==obs["turn"] and OUTCOME.get(t.get("status"))==obs["outcome"],
             "PROVIDER_TERMINAL_FRAME_MISMATCH")
    else:
        state=read_json(folder/"state.json")
        need(raw_event.get("local")=="no_turn_start_transmitted" and state.get("turn_start_sent_or_possible") is False,
             "PROVIDER_NONDELIVERY_PROOF_MISMATCH")
    src=report.get("callback_source")
    if src=="raw_final_answer":
        need(obs["state"]=="terminal" and obs["outcome"]=="completed","PROVIDER_COMPLETION_TERMINAL")
        f=private_read(folder/"final-message.raw");envelope=read_json(folder/"final-message-envelope.json")
        frame2=base64.b64decode(envelope["provider_frame_b64"],validate=True)
        need(envelope["binding"]==b and envelope["thread"]==report["thread"] and envelope["turn"]==obs["turn"]
             and sha(f)==envelope["text_sha256"]==report["callback_raw_sha256"]
             and sha(frame2)==envelope["provider_frame_sha256"],"PROVIDER_RAW_CALLBACK_CHANGED")
        msg=strict_json(frame2);p=msg["params"];item=p["item"]
        need(msg["method"]=="item/completed" and p["threadId"]==report["thread"] and p["turnId"]==obs["turn"]
             and item["type"]=="agentMessage" and item["phase"]=="final_answer" and item["text"].encode()==f,
             "PROVIDER_RAW_CALLBACK_PROVENANCE")
        val=strict_json(f)
        need(set(val)=={"operation","payload"} and val["operation"]==cb["operation"] and val["payload"]==cb["payload"],
             "PROVIDER_RAW_CALLBACK_MISMATCH")
    elif src=="provider_terminal_failure":
        need(obs["state"]=="terminal" and obs["outcome"] in ("failed","cancelled") and cb["operation"]=="fail",
             "PROVIDER_FAILURE_UNCONFIRMED")
    elif src=="verified_local_no_send":
        need(obs["state"]=="not_delivered" and obs["turn"] is None and cb["operation"]=="fail",
             "PROVIDER_NONDELIVERY_UNCONFIRMED")
    else:raise ValueError("PROVIDER_CALLBACK_SOURCE")
    return obs,cb


def current_status(session,binding,minimum_seq,status=None):
    """Fresh trusted producer readback; never trust a stale launch alone."""
    if status is None:
        try:status=session.execute({"action":"durable-status","payload":{}})
        except Exception as exc:raise ProducerAuthorizationError("PROVIDER_STATUS_UNCERTAIN") from exc
    need(isinstance(status,dict) and status.get("project")==binding["project"]
         and type(status.get("seq")) is int and status["seq"]>=minimum_seq
         and status.get("pending_receipt") is False and status.get("history_unverified") is False
         and not any(status.get(k) for k in ("error","unknown","reconcile"))
         and status.get("run") is False and status.get("launch") is False
         and isinstance(status.get("endpoints"),list),"PROVIDER_STATUS_UNCERTAIN")
    actors=[v for v in status["endpoints"] if isinstance(v,dict) and v.get("actor")==binding["actor"]]
    need(len(actors)==1 and all(actors[0].get(k)==binding[k]
         for k in ("job","attempt","endpoint","start_receipt")),"PROVIDER_CURRENT_BINDING_UNCONFIRMED")
    matches=actors
    return status,matches[0]


def current_intent(session,c,launch):
    b=binding_from_start(c,launch)
    # Live producer exposes its already verified snapshot. Check the actual
    # current job receipt and authority as well as the endpoint projection:
    # a revoked input or cached screen proof cannot authorize real inference.
    from studio.producer_session import ProducerSession
    status=None
    if isinstance(session,ProducerSession):
        from studio import durable
        q,_=session.snapshot()
        row=q.active_rows.get(b["job"])
        need(row and row.get("state")=="running" and row.get("thread")==b["actor"]
             and row.get("role")==c["role"] and row.get("seq")==launch["seq"]
             and durable.receipt(q,row)==b["start_receipt"],"PROVIDER_CURRENT_START_RECEIPT")
        if c["role"]=="worker":
            need(q.active[b["job"]].get("grant")==launch.get("grant"),"PROVIDER_CURRENT_EDIT_GRANT")
        if c["role"]!="inspection":
            n=row["issue"];d=q.info[n]
            need(not d["blocked"] and d["source"]==row["source"],"PROVIDER_CURRENT_INPUT_CHANGED")
            from studio.direct_worker import dependencies_current
            need(dependencies_current(q,row),"PROVIDER_CURRENT_PLAN_CHANGED")
            if row.get("screen_retry_proof") is not None:
                from studio import screen_retry
                need(screen_retry.cached_valid(q,n,row),"PROVIDER_CURRENT_SCREEN_PROOF_INVALID")
        if c["role"]=="inspection":
            from studio import inspection_flow, inspection_inputs
            inspection_inputs.verify_files(q,row)
            expected=inspection_flow.job(q,row)
        else:
            expected=q.job(row)
        # The start record binds authoritative state. The caller's copied
        # job description must be an exact projection of that record and
        # current approved source. A stale display/comparison description is
        # conservatively reconciled rather than used as a prompt input.
        need(data(launch["job"])==data(expected),"PROVIDER_CURRENT_JOB_DESCRIPTION_CHANGED")
        status=durable.status(q)
    status,v=current_status(session,b,launch["seq"],status=status)
    need(v.get("state")=="intent" and v.get("role")==c["role"] and v.get("available") is False
         and "observation" in v and v["observation"] is None and "callback" in v and v["callback"] is None,
         "PROVIDER_CURRENT_INTENT_UNCONFIRMED")
    return status["seq"]


def next_verified(reply,prior,minimum_seq):
    """Completion envelope and nested one-shot must agree exactly."""
    done=reply.get("completion")
    need(isinstance(done,dict) and done.get("job_id")==prior["job"] and type(done.get("seq")) is int
         and done["seq"]>minimum_seq and done.get("poll") is True and done.get("run") is False
         and done.get("launch") is False,"PROVIDER_COMPLETION_RECEIPT_UNCONFIRMED")
    ready=reply.get("phase")=="ready_for_host_delivery"
    nxt=reply.get("next_launch")
    if not ready:
        need(reply.get("run") is False and reply.get("launch") is False and nxt is None,
             "PROVIDER_COMPLETION_ENVELOPE_CONFLICT")
        return None
    need(reply.get("run") is True and reply.get("launch") is True and reply.get("provider_invoked") is False
         and isinstance(nxt,dict),"PROVIDER_COMPLETION_ENVELOPE_CONFLICT")
    d=nxt.get("durable_launch")
    need(isinstance(d,dict) and d.get("project")==prior["project"] and d.get("role") in ROLES,"PROVIDER_NEXT_PROJECT")
    b=binding_from_start({k:d[k] for k in ("project","actor","endpoint","role")},nxt)
    need(b["job"]!=prior["job"] and b["attempt"]!=prior["attempt"]
         and nxt["seq"]>done["seq"],"PROVIDER_NEXT_LAUNCH_STALE")
    return nxt


def run_chain(session,first_launch,prepare,dispatch,*,max_jobs=1,emit=lambda _:None,fixture=False):
    """One trusted producer per call; prepare(verified_launch) gives config,
    request, prompt bytes from pinned input/materialization adapter.

    Multiple host executors may share a separately synchronized producer;
    this function itself is sequential and never invents new admission.
    """
    need(type(max_jobs) is int and 1<=max_jobs<=64,"PROVIDER_CHAIN_LIMIT")
    from studio.producer_session import ProducerSession
    # The fixture transport cannot be connected to a real queue producer,
    # even if a caller mistakenly opts into test mode.
    if fixture:need(not isinstance(session,ProducerSession) and getattr(session,"fixture_only",False) is True,"FIXTURE_PRODUCER_ONLY")
    else:need(isinstance(session,ProducerSession) and session.live is True,"TRUSTED_LIVE_PRODUCER_REQUIRED")
    launch=first_launch;reports=[]
    def stop(**extra):
        # Aggregate known facts over completed/attempted turns. A later
        # no-send error must not erase proof of an earlier actual invocation.
        result={"status":"reconcile","reports":reports,"next_launch":None,**extra}
        invoked=[r.get("provider_invoked") for r in reports]
        if "provider_invoked" in extra:
            invoked.append(extra["provider_invoked"])
            result["current_attempt_provider_invoked"]=extra["provider_invoked"]
        result["provider_invoked"]=True if True in invoked else None if not invoked or None in invoked else False
        sent=[r.get("turn_start_sent_or_possible") for r in reports]
        if "turn_start_sent_or_possible" in extra:
            sent.append(extra["turn_start_sent_or_possible"])
            result["current_attempt_turn_start_sent_or_possible"]=extra["turn_start_sent_or_possible"]
        result["turn_start_sent_or_possible"]=True if True in sent else None if not sent or None in sent else False
        return result
    for _ in range(max_jobs):
        try:
            c,req,prompt=prepare(launch)
            c=config(c)
            need((c["mode"]=="fixture")==fixture,"PROVIDER_CHAIN_MODE_MISMATCH")
            need(data(req["verified_start"])==data(launch),"PROVIDER_PREPARE_LAUNCH_CHANGED")
            binding=binding_from_start(c,launch)
        except Exception:
            if reports:return stop(reason="PROVIDER_PREPARE_UNCONFIRMED")
            raise
        seq=launch["seq"]
        def authorize():
            nonlocal seq
            try:
                actual=current_intent(session,c,launch)
                need(actual>=seq,"PROVIDER_CURRENT_SEQUENCE_ROLLBACK")
                seq=actual
            except Exception as exc:
                raise ProducerAuthorizationError("PROVIDER_CURRENT_INTENT_UNCONFIRMED") from exc
        def forward(event):
            nonlocal seq
            if event.get("kind")=="observation" and event["observation"]["state"] in ("delivered","active"):
                try:reply=session.execute({"action":"durable-observe","payload":event["observation"]})
                except Exception as exc:raise RPCError("PROVIDER_OBSERVATION_UNCERTAIN") from exc
                ob=event["observation"]
                need(isinstance(reply,dict) and not any(reply.get(k) for k in ("error","unknown","reconcile"))
                     and reply.get("confirmed") is not False and reply.get("host_attested") is True
                     and reply.get("state")==ob["state"] and type(reply.get("seq")) is int
                     and reply["seq"]>seq and reply.get("run") is False and reply.get("launch") is False,
                     "PROVIDER_OBSERVATION_UNCERTAIN")
                status,v=current_status(session,ob,reply["seq"])
                need(v.get("state")==ob["state"] and v.get("role")==c["role"] and v.get("callback") is None
                     and v.get("observation")==dict(state=ob["state"],turn=ob["turn"],
                     receipt=ob["provider_receipt"],evidence=ob["provider_evidence"],
                     observed_at=ob["observed_at"],outcome=ob["outcome"]),
                     "PROVIDER_OBSERVATION_UNCERTAIN")
                seq=status["seq"]
            emit(event)
        try:report=run(c,req,prompt,forward,authorize=authorize)
        except ProducerAuthorizationError:return stop(reason="PROVIDER_CURRENT_INTENT_UNCONFIRMED")
        except ProviderRunFailure as exc:return stop(reason="PROVIDER_RESULT_UNCONFIRMED",**exc.evidence)
        reports.append(report)
        if report.get("callback") is None:return stop()
        try:obs,cb=checked_completion(c,report,fixture=fixture)
        except Exception:return stop(reason="PROVIDER_COMPLETION_EVIDENCE_UNCONFIRMED")
        # A no-send provider/config/quota failure is a terminal fail for the
        # current job only, not permission to generate an admission/fail loop.
        no_send=obs["state"]=="not_delivered"
        p=dict(dispatch,max_steps=0) if no_send else dispatch
        try:reply=session.execute({"action":"complete-and-dispatch","payload":{"kind":"durable",
                                      "observation":obs,"callback":cb,"dispatch":p}})
        except Exception:return stop()
        if (not isinstance(reply,dict) or reply.get("project")!=binding["project"]
            or reply.get("completion_confirmed") is not True
            or any(reply.get(k) for k in ("error","unknown","reconcile"))):
            return stop()
        try:nxt=next_verified(reply,binding,seq)
        except (ValueError,TypeError,KeyError,AttributeError):return stop(reason="PROVIDER_COMPLETION_ENVELOPE_CONFLICT")
        if no_send:
            if nxt is not None:return stop(reason="PROVIDER_UNEXPECTED_DISPATCH_AFTER_NO_SEND")
            return {"status":"provider_blocked","reports":reports,"completion":reply,"next_launch":None}
        if nxt is None:return {"status":"completed","reports":reports,"completion":reply,"next_launch":None}
        launch=nxt
    return {"status":"bounded","reports":reports,"next_launch":launch}
