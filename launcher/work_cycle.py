"""Single writer for a trusted native Work adapter. No built-in Work transport."""
import argparse
import fcntl
import os
from datetime import datetime, UTC
from importlib.metadata import entry_points
import json
from pathlib import Path

from launcher import cold_handoff
from launcher.event_host import EventHost
from studio import completion, durable, hold_retry, human_notify, monitor, operations, quality_report, work_routes
from studio.api import data, need, sha
from studio.producer_session import ProducerSession
from studio.project import load


class WorkCycle:
    def __init__(self, config, journal, port):
        self.port = port
        project = load(config)
        roles = list(port.roles)
        need(project.cfg.get("research_intake_v1") and port.project == project.identity
             and roles and set(roles) <= {"research","worker","inspection","review"}
             and port.source in ("replay","work"), "WORK_BINDING")
        policy = dict(native_roles=roles, durable_actors=[], max_steps=8, allow_review_pass=False)
        self.host = EventHost(ProducerSession(str(config), True), project.identity, policy, journal)
        self.host.db.execute("CREATE TABLE IF NOT EXISTS reports(project TEXT PRIMARY KEY, state TEXT)")
        self.waiting = {}

    def model_available(self):
        supports = getattr(self.port,"supports_model",None)
        try:
            return callable(supports) and supports(hold_retry.MODEL) is True
        except (TimeoutError,ConnectionError):
            return False

    def launch_record(self,job):
        row=self.host.db.execute("SELECT result FROM events WHERE project=? AND id=?",
                                 (self.host.project,"launch-"+job)).fetchone()
        return json.loads(row[0]) if row else {}

    def read(self, key):
        # Only accept official, job-bound observations. Never synthesize a
        # terminal receipt from an answer, elapsed time or missing process.
        if key["role"] not in self.host.dispatch["native_roles"]:
            return None
        body = self.port.read_result(dict(key))
        if body is not None:
            need(body["kind"] == "native", "WORK_NATIVE_REQUIRED")
        if key.get("model"):
            job=key["job"]
            launch=self.launch_record(job)
            if body is None:
                if not launch.get("confirmed"):
                    self.waiting[job]=launch.get("status","delivery_unknown")
            else:
                terminal=body["terminal"]
                if (terminal.get("actual_model")!=key["model"] or launch.get("status")=="model_mismatch"
                        or launch.get("turn") and launch["turn"]!=terminal.get("turn")):
                    self.waiting[job]="model_or_turn_mismatch"
                    return None
        return body

    def approve(self, key, digest):
        if self.port.approved(key,digest) is True:
            return True
        self.waiting[key["job"]] = "operator_approval_required"
        return False

    def deliver(self, offer):
        h, port = self.host, self.port
        job, role = offer["job"], offer["role"]
        route = offer["work_assignment"]
        if offer["status"] == "policy_hold" or route["mode"] != "native":
            return "policy_hold"
        model=offer.get("model")
        if model and (model!=hold_retry.MODEL or not self.model_available()):
            return "model_unavailable"
        if port.authorize(dict(offer,work_assignment=dict(route))) is not True:
            return "not_authorized"
        q,tip = h.snapshot()
        if offer not in h._offers(q):
            return "assignment_changed"
        if offer["status"] == "quality_capture_required":
            if port.capture(offer) is not True:
                return "quality_capture_required"
            h.session._one("quality-ready",dict(job=job),expected=tip)
            return "quality_ready"
        r = q.active_rows[job]
        if r.get("planning"):
            return "continuation_required"
        review = None
        if role == "review":
            j = q.job(r)
            pin_receipt = j["quality_receipt_sha256"]
            pin = quality_report.review_pin(q.project,j)
            calibration, criterion = port.calibration(offer,j)
            review = cold_handoff.inspection(q.project,j,pin,calibration,criterion)
            if review["status"] != "ready":
                return review.get("reason","review_inputs_required")
        else:
            check = h.admit(offer,never_dispatched=port.never_dispatched(offer) is True)
            if check["status"] != "ready":
                return "needs_input"
        parent, reserve = port.workspace(offer)
        need(Path(parent).is_dir() and type(reserve) is int and reserve >= 0, "WORK_SPACE")

        def check_start(fresh):
            row = fresh.active_rows[job]
            need(row["state"]=="assigned" and row["seq"]==offer["claim_seq"] and
                 durable.receipt(fresh,row)==offer["claim_receipt"] and work_routes.pinned(fresh,row)==route
                 and port.authorize(offer) is True,"WORK_OFFER_CHANGED")
            if role == "review":
                need(quality_report.review_pin(fresh.project,fresh.job(fresh.active_rows[job]))==pin,
                     "WORK_REVIEW_CHANGED")

            if model:
                need(hold_retry.request(row)==model and self.model_available(),"MODEL_UNAVAILABLE")
                fresh._requested_model=model
            # Only fence after all pre-CAS checks pass.
            h.db.execute("INSERT INTO events VALUES (?,?,?,NULL)", (*key,sha(data(offer))))

        # Once start is committed this job is no longer an offer, even after
        # restart or an unknown send. Persist only the uncertain CAS fence.
        key = (h.project,"start-"+job)
        start = h.session._one("start",dict(job=job,thread=route["thread"]),
                                   expected=tip,precheck=check_start)
        h.db.execute("DELETE FROM events WHERE project=? AND id=?",key)
        if start.get("run") is not True:
            return "start_declined"
        j = start["job"]
        need(j["job"]==job and j["role"]==role,"WORK_START")
        if review is not None:
            need(j["candidate"]==r["candidate"] and j["quality_receipt_sha256"]==pin_receipt,
                 "WORK_REVIEW_CHANGED")
            staged = cold_handoff.stage(review["packet"],q.model.path(j["candidate"]),
                         lambda k:review["paths"][k].read_bytes(),parent,reserve_bytes=reserve)
            packet = review["packet"]
        else:
            staged = h.stage_ticket(start,parent,reserve_bytes=reserve)
            packet = staged.get("packet")
        if staged["status"] != "ready":
            return "awaiting_confirmed_stop"
        current,_ = h.snapshot()
        current_row = current.active_rows[job]
        need(work_routes.pinned(current,current_row)==route and
             current_row["thread"]==route["thread"],"WORK_ROUTE_CHANGED")
        contract = completion.native_contract(current,job)
        # Trusted adapter retains binding and grants. Only folder goes to the role.
        try:
            receipt = port.dispatch_once(contract,route,staged["folder"],start,packet,
                                         **({"model":model} if model else {}))
        except (TimeoutError,ConnectionError):
            receipt = None
        if not (type(receipt) is dict and receipt.get("contract")==contract and
                durable.ident(receipt.get("turn"))):
            return "delivery_unknown"
        if not model:
            return "dispatch_acknowledged"
        actual=receipt.get("actual_model")
        confirmed=receipt.get("started") is True and actual==model
        status=("start_confirmed" if confirmed else "model_mismatch" if actual and actual!=model
                else "awaiting_start_confirmation")
        # Store only host observations in the existing private recovery journal.
        record=dict(turn=receipt["turn"],confirmed=confirmed,status=status,
                    actual_model=actual if durable.ident(actual) else None)
        h.db.execute("INSERT INTO events VALUES (?,?,?,?)",
                     (h.project,"launch-"+job,sha(data(contract)),data(record).decode()))
        return status

    def retry(self):
        # Separate an explicit reassessment decision from a single retry
        # for a confirmed transient failure. Never classify by prose.
        h = self.host
        q,tip = h.snapshot()
        if ("research" not in h.dispatch["native_roles"] or q.legacy or q.missing
                or q.pending_promotion or q.outbox_status.get("hard_block")
                or q.outbox_status.get("completed_unregistered")):
            return
        enabled=q.project.cfg.get(hold_retry.FIELD)
        rows=q.managed.items()
        if enabled:
            from studio.scheduler import admit
            studies=[dict(role="research",issue=n) for n,r in rows
                     if r["state"]=="held" and hold_retry.FIELD not in r and not q.info[n]["blocked"]]
            studies.sort(key=lambda item:(q.info[item["issue"]]["priority"],int(item["issue"])))
            ready=admit(q.project,studies,q.active_rows.values(),q.ready_count)
            rows=[(o["issue"],q.managed[o["issue"]]) for o in ready]
            rows.extend((n,r) for n,r in q.managed.items() if r["state"]=="failed")
        for n,r in rows:
            if hold_retry.FIELD in r:
                continue
            if enabled and r.get("state")=="held":
                proof=hold_retry.eligible(q,n)
                if not proof:
                    continue
                if not any(rt["role"]=="research" and rt["mode"]=="native" for rt in q.work_routes):
                    self.waiting[n]="waiting_for_work_route"
                    continue
                if not self.model_available():
                    self.waiting[n]="model_unavailable"
                    continue
                decide=getattr(self.port,"research_clearance",None)
                if not decide or decide(dict(proof))!=proof:
                    self.waiting[n]="clearance_required"
                    continue
                event=dict(version="host-event.v1",project=h.project,type="retry",id="retry-"+r["job"],
                           body=dict(issue=n,seq=r["seq"],reason="Authorized Astra reassessment"))
                return h._handle(event,origin=(q,tip),research_clearance=proof)
            if (r.get("role")!="research" or r.get("state") not in ("failed","held")
                    or not r.get("released") or not r.get("ticket_study") or q.info[n]["blocked"]):
                continue
            proof = dict(project=h.project,issue=n,job=r["job"],seq=r["seq"],receipt=q.board["heads"][n])
            clearance = None
            if r["state"]=="held":
                decide = getattr(self.port,"research_clearance",None)
                proof["source"] = q.info[n]["source"]
                if r.get("event")!="finish" or not decide or decide(dict(proof))!=proof:
                    continue
                clearance = proof["receipt"],proof["source"]
                reason = "Authorized research reassessment"
            else:
                if (r.get("retry_reason") or r.get("source")!=q.info[n]["source"]
                        or self.port.transient_failure(proof) is not True):
                    continue
                reason = "Transient research failure"
            event = dict(version="host-event.v1",project=h.project,type="retry",id="retry-"+r["job"],
                         body=dict(issue=n,seq=r["seq"],reason=reason))
            return h._handle(event,origin=(q,tip),research_clearance=clearance)

    def report(self):
        h = self.host
        q,_ = h.snapshot()
        runtime = self.port.inventory()
        signals = self.port.signals(q.rev,q.board["seq"])
        now = datetime.now(UTC)
        snap = dict(board=q.board,ref=q.rev,issues=q.issues,captured_at=monitor.fmt(now))
        previous = h.db.execute("SELECT state FROM reports WHERE project=?",(h.project,)).fetchone()
        inp = dict(snapshot=snap,runtime=runtime)
        report,state = operations.report(q.project,dict(monitor_input=inp),
                   json.loads(previous[0]) if previous else None,source=self.port.source,now=now,
                   signals=signals)

        def save():
            h.db.execute("INSERT OR REPLACE INTO reports VALUES (?,?)",(h.project,data(state).decode()))

        def update(feedback):
            result = human_notify.evaluate(q.project,dict(monitor_input=inp,feedback=feedback),
                                     state["policy"],now=now,trusted_signals=signals)
            state["policy"] = result["state"]
            save()
            return result["authorized_attempts"]

        # Drafts are never authority. Claim the exact current proposal and
        # persist its unique attempt before sending through the host.
        claims = []
        feedback = []
        for incident,record in state["policy"]["incidents"].items():
            active = record.get("inflight")
            if active:
                attempt = active["attempt"]
                observation = self.port.notice_status(attempt["delivery_id"])
                if observation is not None:
                    feedback.append(observation)
            proposal = record.get("pending")
            if proposal and record["verified"] and self.port.allow_notice(proposal) is True:
                claims.append(dict(kind="attempt",incident=incident,episode=proposal["episode"],
                                   proposal_id=proposal["proposal_id"]))
        sent = 0
        if claims or feedback:
            for attempt in update(feedback+claims):
                receipt = self.port.notify_once(h.project,attempt)
                if receipt is not None:
                    need(receipt["delivery_id"]==attempt["delivery_id"],"WORK_NOTICE_ID")
                    update([receipt])
                    sent += int(receipt["kind"]=="delivered")
        elif not previous or self.changed(json.loads(previous[0]),state):
            save()
        retries={}
        for n,r in q.managed.items():
            model=hold_retry.request(r)
            if not model:
                continue
            state=r["state"]
            row=dict(requested_model=model,ledger_state=state,confirmed=False,source=self.port.source)
            if state in ("running","held","failed"):
                row.update(self.launch_record(r["job"]))
            if state=="running":
                row["status"]=self.waiting.get(r["job"],row.get("status","delivery_unknown"))
            elif state in ("held","failed"):
                row.update(status="retry_stopped",event=r["event"])
            elif state!="assigned" and n in q.blocked:
                row.update(status="waiting",reason=q.blocked[n])
            else:
                row["status"]="awaiting_start"
            retries[n]=row
        return dict(summary=report["summary_ja"],work_running=report["work_running"],
                    queue=report["queue_status"],notifications=sent,astra_retries=retries)

    @staticmethod
    def changed(previous,current):
        # Ignore observation timestamps alone on an idle poll. Keep episode
        # clocks, inventory observations, receipts and all other transitions.
        old = previous["policy"]
        old["at"] = current["policy"]["at"]
        old["monitor"]["at"] = current["policy"]["monitor"]["at"]
        return previous != current

    def run(self, wait, *, interval=2.0):
        h = self.host
        for batch in h.run(self.read,wait,interval=interval,changes=getattr(self.port,"changes",None),
                           never_dispatched=self.port.never_dispatched,approve_review=self.approve):
            if batch.get("reconcile") or batch.get("skipped"):
                yield batch
                continue
            retried = self.retry()
            if retried and retried.get("reconcile"):
                yield retried
                return
            offers = h.pending() if retried else batch["pending"]
            status = {offer["job"]:self.deliver(offer) for offer in offers}
            yield self.report() | dict(completed=batch["completed"],dispatch=status,
                                       waiting=dict(self.waiting),retry=bool(retried))
            self.waiting.clear()


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config",required=True)
    parser.add_argument("--journal",required=True)
    parser.add_argument("--live",action="store_true")
    parser.add_argument("--once",action="store_true")
    args = parser.parse_args(argv)
    plugins = list(entry_points(group="blender_workflow.host",name="native"))
    if not args.live or len(plugins)!=1:
        print(json.dumps(dict(status="live_required" if not args.live else "host_unavailable",
                              started=False,delivered=False)))
        return 2
    # Same private journal for all invocations of this project.
    with os.fdopen(os.open(args.journal,os.O_CREAT|os.O_RDWR|os.O_NOFOLLOW,0o600),"r+b") as lock:
        fcntl.flock(lock,fcntl.LOCK_EX|fcntl.LOCK_NB)
        return serve(args,plugins[0])


def serve(args,plugin):
    port = plugin.load()(load(args.config).identity)
    cycle = WorkCycle(args.config,args.journal,port)
    try:
        for item in cycle.run(port.wait):
            print(json.dumps(item,ensure_ascii=False),flush=True)
            if item.get("reconcile"):
                return 3
            if args.once:
                break
    finally:
        cycle.host.close()
    return 0


if __name__=="__main__":
    raise SystemExit(main())
