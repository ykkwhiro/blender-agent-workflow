"""Single writer for a trusted native Work adapter. No built-in Work transport."""
import argparse
import fcntl
import os
from time import monotonic
from datetime import datetime, UTC
from importlib.metadata import entry_points
import json
from pathlib import Path

from launcher import cold_handoff
from launcher.event_host import EventHost
from launcher.work_runtime import WorkRuntime
from launcher.ticket_worker import TicketWorker
from launcher.ticket_queue import pull_next, accepts
from studio import completion, hold_retry, human_notify, monitor, operations, quality_report, work_routes
from studio.api import data, need, sha
from studio.producer_session import ProducerSession
from studio.project import load


class WorkCycle:
    def __init__(self, config=None, journal=None, port=None, *, host=None, runtime=None,
                 worker_factory=TicketWorker, queue_pull=pull_next):
        self.port = port
        self.waiting = {}
        self.host = self._connect(config, journal, port) if host is None else host
        self.runtime = WorkRuntime(self.host, port, self.waiting) if runtime is None else runtime
        self.worker_factory = worker_factory
        self.queue_pull = queue_pull

    @staticmethod
    def _connect(config, journal, port):
        project = load(config)
        roles = list(port.roles)
        need(project.cfg.get("research_intake_v1") and port.project == project.identity
             and roles and set(roles) <= {"research","worker","inspection","review"}
             and port.source in ("replay","work"), "WORK_BINDING")
        policy = dict(native_roles=roles, durable_actors=[], max_steps=8, allow_review_pass=False)
        host = EventHost(ProducerSession(str(config), True), project.identity, policy, journal,
                         defer_refill=True)
        host.db.execute("CREATE TABLE IF NOT EXISTS reports(project TEXT PRIMARY KEY, state TEXT)")
        return host

    def launch_window(self, q):
        return self.runtime.launch_window(q)

    def deliver(self, offer):
        h, port = self.host, self.port
        job, role = offer["job"], offer["role"]
        route = offer["work_assignment"]
        if offer["status"] == "policy_hold" or route["mode"] != "native":
            return "policy_hold"
        model=offer.get("model")
        if model and (model!=hold_retry.MODEL or not self.runtime.model_available()):
            return "model_unavailable"
        if port.authorize(dict(offer,work_assignment=dict(route))) is not True:
            return "not_authorized"
        q,tip = h.snapshot()
        if offer not in h._offers(q):
            return "assignment_changed"
        if not accepts(port, route, q.active_rows[job]):
            return "stage_changed"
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

        context_id = self.runtime.open_context(route["actor"], job)
        if context_id is None:
            return "fresh_context_unavailable"

        def validate(fresh):
            need(port.authorize(offer) is True,"WORK_OFFER_CHANGED")
            need(accepts(port, route, fresh.active_rows[job]), "WORK_STAGE_CHANGED")
            if role == "review":
                need(quality_report.review_pin(fresh.project,fresh.job(fresh.active_rows[job]))==pin,
                     "WORK_REVIEW_CHANGED")
            if model:
                need(self.runtime.model_available(),"MODEL_UNAVAILABLE")

        start = h.start_offer(offer,tip,validate)
        if start.get("run") is not True:
            return start.get("reason","start_declined")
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
        if not hold_retry.qa_current(current,current_row):
            return "awaiting_confirmed_stop"
        return self.runtime.dispatch(contract, route, staged, start, packet, model, context_id=context_id)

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
            ready=hold_retry.ordered(q)
            rows=[(o["issue"],q.managed[o["issue"]]) for o in ready]
            rows.extend((n,r) for n,r in q.managed.items() if r["state"]=="failed" and r.get("role")=="research")
        for n,r in rows:
            if hold_retry.FIELD in r:
                continue
            if enabled and hold_retry.candidate(r):
                proof=hold_retry.eligible(q,n)
                if not proof:
                    continue
                if not any(rt["role"]=="research" and rt["mode"]=="native" for rt in q.work_routes):
                    self.waiting[n]="waiting_for_work_route"
                    continue
                if not self.runtime.model_available():
                    self.waiting[n]="model_unavailable"
                    continue
                decide=getattr(self.port,"research_clearance",None)
                if not decide or decide(dict(proof))!=proof:
                    self.waiting[n]="clearance_required"
                    continue
                return h.retry_study(q,tip,proof)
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
        try:
            runtime = self.port.inventory()
        except (TimeoutError, ConnectionError):
            runtime = None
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
                row.update(self.runtime.launch_record(r["job"]))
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

    def drain(self):
        """Deliver old offers first, then claim one at a time under fresh admission."""
        h = self.host
        sent, attempted = {}, set()
        retry_checked = retried = False
        claims = 0
        while True:
            h._clear()
            q, tip = h.snapshot()
            roles, error = self.launch_window(q)
            if error:
                self.waiting["inventory"] = error
                break
            offers = h._offers(q)
            # A successful quality capture changes the offer. Re-read it and
            # allow the actual review start without waiting for another event.
            offer = next((o for o in offers if o["role"] in roles
                          and o["status"] != "policy_hold" and o["work_assignment"]["mode"] == "native"
                          and (o["job"], o["status"] == "quality_capture_required") not in attempted), None)
            if offer:
                job = offer["job"]
                attempted.add((job, offer["status"] == "quality_capture_required"))
                sent[job] = self.deliver(offer)
                if sent[job] in ("delivery_unknown","awaiting_confirmed_stop","model_mismatch"):
                    self.waiting[job] = sent[job]
                continue
            for o in offers:
                if o["work_assignment"]["mode"] == "native" and o["role"] in h.dispatch["native_roles"]:
                    roles.discard(o["role"])
                    self.waiting.setdefault(o["job"], sent.get(o["job"], "prior_start_pending"))
            if claims >= h.dispatch["max_steps"]:
                self.waiting["refill"] = "batch_limit"
                break
            step = self.queue_pull(h, q, tip, roles, self.waiting, worker_factory=self.worker_factory,
                             stages=getattr(self.port, "ticket_stages", None),
                             pick=getattr(self.port, "pick_ticket", None))
            if step:
                if step.get("reconcile"):
                    return step | dict(dispatch=sent)
                if step.get("assigned_job"):
                    claims += 1
                    continue
                if step.get("reason") in ("maintenance_step_budget_exhausted", "ticket_changed"):
                    self.waiting["refill"] = step["reason"]
                break
            if ("research" in roles and not retry_checked
                    and any(r["role"] == "research" and r["mode"] == "native" for r in q.work_routes)):
                retry_checked = True
                result = self.retry()
                if result:
                    if result.get("reconcile"):
                        return result | dict(dispatch=sent)
                    retried = True
                    continue
            break
        return dict(dispatch=sent, waiting=dict(self.waiting), retry=retried)

    def run(self, wait, *, interval=2.0):
        h = self.host
        feed = getattr(self.port, "changes", None)
        deadline = None

        def recheck():
            return deadline is not None and monotonic() >= deadline

        for batch in h.run(self.runtime.read,wait,interval=interval,changes=feed,recheck=recheck,
                           never_dispatched=self.port.never_dispatched,approve_review=self.runtime.approve):
            if batch.get("reconcile") or batch.get("skipped"):
                yield batch
                continue
            result = self.drain()
            if result.get("reconcile"):
                yield result
                return
            deadline = monotonic() + 30 if self.waiting else None
            yield self.report() | dict(completed=batch["completed"]) | result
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
