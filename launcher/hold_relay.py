"""One-shot read-only Work handoff and trusted study intake. No provider calls."""
import argparse
import fcntl
import json
import os
from pathlib import Path
import sys

from launcher import cold_handoff
from launcher.event_host import EventHost
from launcher.ticket_context import context
from studio import completion, durable, hold_retry, research_intake, work_routes
from studio.api import data, digest, jsonfile, need, sha, unique
from studio.producer_session import ProducerSession
from studio.project import load


def scope(q, root):
    # A private batch clearance covers only the registered destinations and
    # the precise current HOLD evidence. A preview grants nothing by itself.
    return dict(project=q.project.identity, role="research", model=hold_retry.MODEL,
                routes=sha(data(q.project.cfg.get("work_routes_v1"))), shared=str(root))


def preview(q, root):
    grants = {}
    for n in q.managed:
        proof = hold_retry.eligible(q,n)
        if proof:
            grants[n] = sha(data(hold_retry.marker(proof)))
    return scope(q,root) | dict(tickets=grants)


def eligible(q, approved, root, row):
    n = row["issue"]
    marker = row.get(hold_retry.FIELD)
    return (q.project.cfg.get(hold_retry.FIELD) is True and marker
            and marker["model"]==hold_retry.MODEL and n in q.managed
            and not q.info[n]["blocked"] and marker["source"]==q.info[n]["source"]
            and approved.get("tickets",{}).get(n)==sha(data(marker))
            and approved==scope(q,root)|dict(tickets=approved["tickets"])
            and marker["inputs"]==sha(data(research_intake.study_inputs(q,n,row))))


def select(q, approved, root, policy):
    # Only claim an authorized, initial study. Never claim a different role,
    # a pending plan or a pending publication as a side effect of polling.
    need(not q.outbox_status.get("publishing") and not q.outbox_status.get("posting")
         and not q.outbox_status.get("hard_block") and not q.outbox_status.get("completed_unregistered"),
         "RELAY_OUTBOX_PENDING")
    work_routes.restrict(q,policy)
    q.eligible = [o for o in q.eligible if o["role"]=="research" and not o.get("task")
                  and q.rows.get(o["issue"],{}).get("event")=="retry"
                  and eligible(q,approved,root,q.rows[o["issue"]])]
    return q.eligible[0]["issue"] if q.eligible else None


def issue(h, approved, root, reserve):
    h._clear()
    q,tip = h.snapshot()
    need(approved==scope(q,root)|dict(tickets=approved.get("tickets")) and
         type(approved["tickets"]) is dict, "RELAY_APPROVAL_SCOPE")
    for offer in h._offers(q):
        row = q.active_rows[offer["job"]]
        if (offer.get("model")==hold_retry.MODEL and offer["role"]=="research"
                and row.get("study_only") and not row.get("study") and eligible(q,approved,root,row)):
            return emit(h,q,tip,offer,approved,root,reserve)
    n = select(q,approved,root,h.dispatch)
    if n is None:
        if not any(r["role"]=="research" and r["mode"]=="native" for r in q.work_routes):
            return dict(status="waiting_for_work_route")
        for opt in hold_retry.ordered(q):
            proof = hold_retry.eligible(q,opt["issue"])
            if not proof or approved["tickets"].get(proof["issue"])!=sha(data(hold_retry.marker(proof))):
                continue
            result = h.retry_study(q,tip,proof)
            need(not result.get("reconcile") and not result.get("duplicate"), "RELAY_RECONCILE")
            q,tip = h.snapshot()
            n = select(q,approved,root,h.dispatch)
            break
    if n is None:
        return dict(status="no_authorized_study")
    def check(current):
        need(select(current,approved,root,h.dispatch)==n,"RELAY_SELECTION_CHANGED")
    claim = h.session._one("tick",{},expected=tip,precheck=check,confirm_claim=True)
    q,tip = h.snapshot()
    need(claim.get("launch") and claim["issue"]==n,"RELAY_CLAIM_CHANGED")
    offer, = [o for o in h._offers(q) if o["job"]==claim["job_id"]]
    return emit(h,q,tip,offer,approved,root,reserve)


def emit(h,q,tip,offer,approved,root,reserve):
    job = offer["job"]
    def check(current):
        row = current.active_rows[job]
        need(offer["role"]==row["role"]=="research" and row.get("study_only")
             and not row.get("study") and row["basis"]==current.basis
             and eligible(current,approved,root,row), "RELAY_INPUT_CHANGED")
    check(q)
    if not hold_retry.qa_current(q,q.active_rows[job]):
        return dict(status="hold_qa_required")
    packet = h.admit(offer,never_dispatched=True)
    if packet["status"]!="ready":
        return dict(status="needs_input")
    packet.pop("target",None)
    need(packet["context"]["task"]=="research" and packet["context"]["allow_edit"] is False,
         "RELAY_READ_ONLY")
    staged = cold_handoff.stage(packet,q.model.path(q.basis),h._reader(q,q.job(q.active_rows[job])),
                                root,reserve_bytes=reserve)
    if staged["status"]!="ready":
        return dict(status=staged.get("reason","needs_input"))
    folder = staged["folder"]
    text = (folder/"prompt.txt").read_text(encoding="utf-8")
    start = h.start_offer(offer,tip,check)
    if start.get("reason")=="hold_qa_required":
        return dict(status=start["reason"])
    need(start.get("run") is True and not start.get("grant"),"RELAY_START_DECLINED")
    current,_ = h.snapshot()
    check(current)
    row = current.active_rows[job]
    route = work_routes.pinned(current,row)
    need(route==offer["work_assignment"] and row["thread"]==route["thread"]
         and context(start["job"])==context(current.job(row))==packet,"RELAY_START_CHANGED")
    contract = completion.native_contract(current,job)
    # Only the fixed prompt and a reference to this one private input folder
    # cross the chat boundary. The producer retains the ledger and contract.
    need(digest(folder/"context.json")==packet["context_sha256"]
         and digest(folder/"model.blend")==packet["context"]["model_sha256"]
         and all(digest(folder/ref["sha256"])==ref["sha256"] for ref in packet["context"]["materials"]),
         "RELAY_STAGE_CHANGED")
    text += "入力フォルダー " + json.dumps(str(folder),ensure_ascii=False) + "\n"
    text += "context.json SHA256 " + packet["context_sha256"] + "\n"
    request = dict(threadId=route["thread"], model=hold_retry.MODEL, input=text)
    record = dict(status="relay_issued",confirmed=False,thread=route["thread"],
                  request_sha256=sha(data(request)),actual_model=None)
    if not hold_retry.qa_current(current,row):
        return dict(status="awaiting_confirmed_stop",job=job)
    # Never reprint an issued request, even if the caller loses stdout.
    h.db.execute("INSERT INTO events VALUES (?,?,?,?)",
                 (h.project,"launch-"+job,sha(data(contract)),data(record).decode()))
    return dict(status=record["status"],job=job,request=request,request_sha256=record["request_sha256"])


def report(h,job,reply=None):
    key = (h.project,"launch-"+job)
    stored = h.db.execute("SELECT digest,result FROM events WHERE project=? AND id=?",key).fetchone()
    need(stored and stored[1],"RELAY_UNKNOWN_JOB")
    record = json.loads(stored[1])
    need("request_sha256" in record,"RELAY_UNKNOWN_JOB")
    if reply is not None:
        # A transcription is advisory only. Never derive an actual model,
        # provider receipt, completion or a stop from the chat response.
        need(set(reply)=={"threadId","turnId","admissionOutcome"} and
             reply["threadId"]==record["thread"] and durable.ident(reply["turnId"])
             and durable.ident(reply["admissionOutcome"]),"RELAY_ADMISSION_FIELDS")
        receipt = dict(turn=reply["turnId"],admissionOutcome=reply["admissionOutcome"])
        if "turn" in record:
            need(all(record[k]==v for k,v in receipt.items()),"RELAY_REPLY_CHANGED")
        else:
            q,_ = h.snapshot()
            need(stored[0]==sha(data(completion.native_contract(q,job))),"RELAY_JOB_CHANGED")
            record.update(receipt,status="admission_reported")
            with h.db:
                h.db.execute("BEGIN IMMEDIATE")
                h.db.execute("INSERT INTO events VALUES (?,?,?,?)",
                    (h.project,"relay-turn-"+sha(data([record["thread"],record["turn"]])),stored[0],data(dict(job=job)).decode()))
                h.db.execute("UPDATE events SET result=? WHERE project=? AND id=?",
                             (data(record).decode(),*key))
    if reply is None:
        saved = h.db.execute("SELECT result FROM events WHERE project=? AND id=?",
                             (h.project,"result-"+job)).fetchone()
        if saved and saved[0]:
            done = json.loads(saved[0])
            if done.get("study_receipt") and done.get("completion_confirmed"):
                record.update(status="study_received",study_receipt=done["study_receipt"],
                              completion_confirmed=True,seq=done["seq"],state=done["state"])
    return record | dict(job=job,requested_model=hold_retry.MODEL)


def check_binding(h,contract,stamp):
    job = contract["job"]
    for key in ("launch-"+job,"relay-turn-"+stamp["turn_sha256"]):
        saved = h.db.execute("SELECT digest FROM events WHERE project=? AND id=?",
                             (h.project,key)).fetchone()
        need(saved and saved[0]==sha(data(contract)),"WORK_STUDY_BINDING")



def reconcile_study(h, event, expected, verify):
    """Sole stopped writer. Only a previously admitted v4 study may resume."""
    from studio import ledger
    job = event["body"]["terminal"]["job"]
    stamp = event["body"]["terminal"]["study_receipt"]
    key = (h.project, event["id"], sha(data(event)))
    with h.db:
        h.db.execute("BEGIN IMMEDIATE")
        old = h.db.execute("SELECT result FROM events WHERE project=? AND id=? AND digest=?", key).fetchone()
        need(old, "STUDY_ORIGINAL_EVENT_REQUIRED")
        if old[0] is not None:
            return json.loads(old[0]) | dict(duplicate=True, notification=None)
        need(h.db.execute("SELECT id FROM events WHERE project=? AND result IS NULL",
                          (h.project,)).fetchall()==[(event["id"],)], "HOST_RECONCILE_REQUIRED")
        q, tip = h.snapshot()
        need(q.board["version"]==4 and h.dispatch["max_steps"]==0, "STUDY_LEDGER_REQUIRED")
        folder = q.store.model.root / "ledger-witness-v4"
        prefix = "ack-" + sha(data([q.project.repository, q.project.state_ref])) + "-"
        # The v4 writer fsyncs a witness before attempting a ref update. An
        # unacknowledged attempt cannot be treated as proof of non-application.
        acks = {p.read_bytes() for p in folder.glob(prefix+"*")}
        for path in folder.iterdir():
            if len(path.name)==40:
                raw = path.read_bytes()
                if json.loads(raw)[:2]==[h.project,q.project.state_ref]:
                    need(raw in acks, "STUDY_UNACKNOWLEDGED_WRITE")
        def confirmed(current):
            ack = folder / (prefix+str(current.board["seq"]))
            need(ack.read_bytes()==(folder/current.rev).read_bytes(), "STUDY_ACK_REQUIRED")
        confirmed(q)
        applied = q.rev != expected
        if not applied:
            terminal = verify(q)
            step = completion._chain(h.session,q,tip,completion.policy(h.dispatch,q),
                                     "work_study",dict(terminal=terminal),
                                     reserve_only=True,study_check=verify)
            need(step.get("completion_confirmed") and not step.get("reconcile"), "STUDY_RECONCILE_REQUIRED")
            q,tip = h.snapshot()
            confirmed(q)
        history = q.store.state_history(q.rev)
        _, board, parent = next(history)
        need(parent==expected and board==q.board, "STUDY_TIP_CHANGED")
        _, previous, _ = next(history)
        need(previous["version"]==4 and previous["seq"]+1==board["seq"], "STUDY_PARENT")
        ledger.edge(q.project,parent,previous,board,q.issues)
        row, = [r for r in q.rows.values() if r["job"]==job]
        prior = ledger.receipt(previous,previous["heads"][row["issue"]],q.project)
        need(prior["thread"]==report(h,job)["thread"] and prior["state"]=="running" and prior["job"]==job
             and prior["role"]=="research" and prior.get("study_only")
             and prior["thread"]==row["thread"] and row["seq"]==board["seq"]
             and row["event"]=="finish" and row["released"] and job not in q.active_rows
             and row.get("work_study_v1")==stamp, "STUDY_RECEIPT_CHANGED")
        check_binding(h,dict(project=h.project,job=job,thread=prior["thread"],role=prior["role"],
                             row_seq=prior["seq"],row_receipt=durable.receipt(q,prior)),stamp)
        h.session.snapshot(expected=tip)
        reply = dict(completion_confirmed=True,study_receipt=stamp,seq=row["seq"],state=row["state"],
                     released=True,duplicate=applied,notification=None,provider_invoked=False,
                     launch=False,run=False,reason="already_applied" if applied else "recovered")
        h.db.execute("DELETE FROM questions WHERE project=? AND job=?", (h.project,job))
        h.db.execute("UPDATE events SET result=? WHERE project=? AND id=? AND digest=? AND result IS NULL",
                     (data(reply).decode(),*key))
        return reply


def complete_study(h,job,evidence,*,expected=None):
    """Sole host imports its own official Work observations, never a worker attestation."""
    from datetime import datetime, UTC
    from launcher.ticket_context import result
    from studio import research_evidence

    need(type(evidence) is dict and set(evidence)-{"progress"}=={"idle","request","admission","terminal","observed_at"},
         "WORK_STUDY_FIELDS")
    idle,request,ack,end = (evidence[k] for k in ("idle","request","admission","terminal"))
    need(all(type(v) is dict for v in (idle,request,ack,end)), "WORK_STUDY_FIELDS")
    receipt = report(h,job)
    model = hold_retry.MODEL
    thread = receipt["thread"]
    turn = receipt.get("turn")
    need(receipt["status"] in ("admission_reported","study_received") and receipt["actual_model"] is None
         and idle==dict(threadId=thread,status="idle",model=model)
         and set(request)=={"threadId","model","input"} and request["threadId"]==thread
         and request["model"]==model and sha(data(request))==receipt["request_sha256"],
         "WORK_STUDY_REQUEST")
    need(durable.ident(turn) and receipt["admissionOutcome"]=="started"
         and ack==dict(threadId=thread,turnId=turn,admissionOutcome="started"),
         "WORK_STUDY_ADMISSION")
    need(set(end)=={"threadId","turnId","status","startedAt","completedAt","answer"}
         and end["threadId"]==thread and end["turnId"]==turn and end["status"]=="completed"
         and type(end["answer"]) is dict and end["answer"].get("verdict") in ("studied","hold"),
         "WORK_STUDY_TERMINAL")
    # Some official readers observe an intermediate state. Do not infer it
    # from admission, and never combine different turns or start times.
    if "progress" in evidence:
        need(evidence["progress"]==dict(threadId=thread,turnId=turn,status="inProgress",
                                        startedAt=end["startedAt"]), "WORK_STUDY_PROGRESS")

    def instant(v):
        if type(v) in (int,float):
            return datetime.fromtimestamp(v,UTC)
        need(type(v) is str,"WORK_STUDY_TIME")
        stamp = datetime.fromisoformat(v)
        need(stamp.tzinfo is not None,"WORK_STUDY_TIME")
        return stamp

    # Check the host's observation once, before potentially long ledger reads.
    # Do not replace the original completion time or refresh an old observation.
    # Recovery requires the identical digest already fenced after fresh ingress.
    durable.observed_time(evidence["observed_at"],enforce_fresh=expected is None)
    started = instant(end["startedAt"])
    need(started<=instant(end["completedAt"])<=instant(evidence["observed_at"]),"WORK_STUDY_TIME")
    stamp = dict(requested_model=model,actual_model=None,model_verified=False,
                 request_sha256=receipt["request_sha256"],admission=ack["admissionOutcome"],
                 turn_sha256=sha(data([thread,turn])),started_at=end["startedAt"],
                 completed_at=end["completedAt"],observed_at=evidence["observed_at"],
                 evidence_sha256=sha(data(evidence)))
    if "progress" in evidence:
        stamp["progress"] = "inProgress"

    def verify(q):
        contract = completion.native_contract(q,job)
        row = q.active_rows[job]
        need(q.project.cfg.get(hold_retry.FIELD) and hold_retry.request(row)==model
             and row["role"]=="research" and row.get("study_only") and not row.get("study")
             and contract["thread"]==thread and instant(row["at"])<=started
             and work_routes.pinned(q,row)["mode"]=="native", "WORK_STUDY_JOB")
        check_binding(h,contract,stamp)
        n = row["issue"]
        marker = row[hold_retry.FIELD]
        need(row["basis"]==q.basis and marker["source"]==q.info[n]["source"]
             and marker["inputs"]==sha(data(research_intake.study_inputs(q,n,row)))
             and n in q.managed and not q.info[n]["blocked"],"WORK_STUDY_CHANGED")
        j = q.job(row)
        packet = context(j)
        need(packet["status"]=="ready" and packet["context"]["task"]=="research"
             and not packet["context"]["allow_edit"], "WORK_STUDY_CONTEXT")
        held = end["answer"]["verdict"]=="hold"
        if not request["input"].endswith("context.json SHA256 "+packet["context_sha256"]+"\n"):
            # Old handoffs omitted acceptance from the prior plan only. Match
            # the entire issued projection and allow only a stop, never findings.
            ctx = packet["context"]
            research = ctx["research"]
            prior = research.get("prior_plan",{})
            need(held and "acceptance" in prior, "WORK_STUDY_CONTEXT")
            old = {k:prior[k] for k in ("method","reference")}
            legacy = ctx | {"research":research | {"prior_plan":old}}
            need(request["input"].endswith("context.json SHA256 "+sha(data(legacy))+"\n"),
                 "WORK_STUDY_CONTEXT")
        op,payload = result(dict(run=True,job=j),packet,end["answer"])
        need(op=="finish","WORK_STUDY_INPUTS")
        if held:
            # A stop has a reason, not a declaration of completed research.
            need(research_evidence.valid_start(q,row),"WORK_STUDY_INPUTS")
            q.verify_snapshot()
        else:
            need(research_evidence.prepare(q,row,payload),"WORK_STUDY_INPUTS")
        return contract | dict(operation=op,payload=payload,study_receipt=stamp)

    event = dict(version="host-event.v1",project=h.project,id="result-"+job,type="terminal",
                 body=dict(terminal=dict(job=job,study_receipt=stamp)))
    reply = (h._handle(event,study_check=verify) if expected is None else
             reconcile_study(h,event,expected,verify))
    return reply | dict(job=job,study_receipt=stamp,
                        status="study_received" if reply.get("completion_confirmed") else "reconcile")



def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config",required=True)
    parser.add_argument("--journal",required=True)
    parser.add_argument("--shared",type=Path)
    parser.add_argument("--reserve-bytes",type=int,default=0)
    parser.add_argument("--live",action="store_true")
    action = parser.add_mutually_exclusive_group(required=True)
    action.add_argument("--preview",action="store_true")
    action.add_argument("--approved",type=Path,help="Private operator-approved read-only batch")
    action.add_argument("--record",metavar="JOB",help="Record the Work response from stdin")
    action.add_argument("--status",metavar="JOB")
    action.add_argument("--complete-study",metavar="JOB",
                        help="Sole producer only. Import verified idle Work send and same-turn study from stdin")
    action.add_argument("--reconcile-study",nargs=3,metavar=("JOB","PREVIOUS_REV","SAVED_EVIDENCE"),
                        help="Stopped sole writer only. Reconcile a fenced v4 Work study from original evidence")
    args = parser.parse_args(argv)
    project = load(args.config)
    if args.preview or args.approved:
        need(project.cfg.get(hold_retry.FIELD) and args.shared and args.shared.is_absolute()
             and args.shared.is_dir() and args.reserve_bytes>=0,"RELAY_CONFIGURATION")
        root = args.shared.resolve()
        need(str(root).isprintable(),"RELAY_PATH")
    if args.preview:
        q,_ = ProducerSession(args.config).snapshot()
        out = preview(q,root)
    else:
        need(args.live,"RELAY_LIVE_REQUIRED")
        flags = os.O_RDWR | os.O_NOFOLLOW | (0 if args.reconcile_study else os.O_CREAT)
        with os.fdopen(os.open(args.journal,flags,0o600),"r+b") as lock:
            fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
            policy = dict(native_roles=["research"],durable_actors=[],max_steps=0,allow_review_pass=False)
            h = EventHost(ProducerSession(args.config,True),project.identity,policy,args.journal)
            try:
                if args.reconcile_study:
                    job,rev,path = args.reconcile_study
                    out = complete_study(h,job,jsonfile(path),expected=rev)
                elif args.complete_study:
                    out = complete_study(h,args.complete_study,json.load(sys.stdin,object_pairs_hook=unique))
                elif args.approved:
                    out = issue(h,jsonfile(args.approved),root,args.reserve_bytes)
                else:
                    out = report(h,args.record or args.status,
                                 json.load(sys.stdin,object_pairs_hook=unique) if args.record else None)
            finally:
                h.close()
    if not args.preview:
        out.update(sent_by_program=False,delivery_verified=False,model_verified=False,work_running=None)
    print(data(out).decode(),flush=True)
    return 0


if __name__=="__main__":
    raise SystemExit(main())
