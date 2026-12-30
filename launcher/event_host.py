"""Private, synchronous adapter for one trusted producer. No delivery transport."""
import json
import sqlite3
import secrets
from copy import deepcopy

from studio import completion, durable, inspection_flow, work_routes, ticket_links, hold_retry
from studio.ticket_context import binding_for, context, material, ticket_context
from studio.api import data, need, sha


class EventHost:
    """Keep this journal in a private directory. One caller serializes all events."""

    def __init__(self, session, project, dispatch, journal, *, defer_refill=False):
        need(session.live and not session.research_only, "HOST_PRODUCER_REQUIRED")
        need(durable.digest(project) and dispatch.get("allow_review_pass") is False,
             "HOST_POLICY")
        self.session, self.project = session, project
        self.dispatch = deepcopy(dispatch)
        # Native WorkCycle admits new work only after checking existing deliveries.
        self.defer_refill = defer_refill
        need(str(journal) not in ("",":memory:"), "HOST_PERSISTENT_JOURNAL")
        self.db = sqlite3.connect(journal, isolation_level=None)
        self.db.execute("PRAGMA synchronous=FULL")
        self.db.execute("CREATE TABLE IF NOT EXISTS events "
                        "(project TEXT, id TEXT, digest TEXT, result TEXT, PRIMARY KEY(project,id))")

        self.db.execute("CREATE TABLE IF NOT EXISTS questions "
                        "(project TEXT, job TEXT, fields TEXT, PRIMARY KEY(project,job))")

    def close(self):
        self.db.close()

    def snapshot(self):
        q, tip = self.session.snapshot()
        need(q.project.identity == self.project, "HOST_PROJECT")
        completion.policy(self.dispatch, q)
        need(self.dispatch["allow_review_pass"] is False, "HOST_POLICY")
        return q, tip

    def _clear(self):
        need(not self.db.execute("SELECT 1 FROM events WHERE project=? AND result IS NULL",
                                 (self.project,)).fetchone(), "HOST_RECONCILE_REQUIRED")

    @staticmethod
    def _reader(q, job):
        files = binding_for(job).get("files",{})
        return lambda key: ticket_links.file(q,files[key]["path"]).read_bytes()

    def _context(self, q, row, job, brief):
        if (self.defer_refill and brief is None and q.project.cfg.get("research_intake_v1")
                and (row.get("ticket_study") or row["role"]=="inspection")):
            return ticket_context(job)
        return context(job, brief)

    def prepare_context(self, job, brief, *, read=None):
        """Resolve missing fields before explicit start. Re-project the actual start separately."""
        self._clear()
        q, _ = self.snapshot()
        row = q.active_rows.get(job)
        need(row and row["state"]=="assigned", "HOST_ASSIGNMENT_REQUIRED")
        route = work_routes.pinned(q, row)
        need(self._allowed(route), "HOST_POLICY")
        j = inspection_flow.job(q,row) if row["role"]=="inspection" else q.job(row)
        answer = self._context(q, row, j, brief)
        target = {k:j[k] for k in ("job","issue","base","model_sha256")}
        if brief is None and answer["status"]=="ready" and read is None:
            read = self._reader(q,j)
        if answer["status"]=="ready" and answer["context"]["materials"] and not callable(read):
            answer = dict(status="needs_input",target=target,fields=["material_reader"])
        if answer["status"]=="ready":
            for ref in answer["context"]["materials"]:
                try:
                    material(answer, ref["id"], read)
                except (OSError, KeyError, ValueError):
                    answer = dict(status="needs_input",target=target,
                                  fields=["material:"+ref["id"]])
                    break
        fields = json.dumps(answer["fields"]) if answer["status"]=="needs_input" else None
        old = self.db.execute("SELECT fields FROM questions WHERE project=? AND job=?",
                              (self.project,job)).fetchone()
        if fields is None and old:
            self.db.execute("DELETE FROM questions WHERE project=? AND job=?", (self.project,job))
        elif fields is not None and old!=(fields,):
            self.db.execute("INSERT OR REPLACE INTO questions VALUES (?,?,?)",
                            (self.project,job,fields))
        return answer | {"target":target}

    def questions(self):
        """A completed hold lives on the ticket. Only uncertain handoffs need a journal."""
        q,_ = self.snapshot()
        result = {k:json.loads(v) for k,v in self.db.execute(
            "SELECT job,fields FROM questions WHERE project=?", (self.project,)) if k in q.active_rows}
        for row in (*q.rows.values(),*q.inspections.values()):
            reason = row.get("reason") or ""
            if row.get("state")=="held" and row.get("job") and reason.startswith("Required input: "):
                result[row["job"]] = reason.removeprefix("Required input: ").split(", ")
        return result

    def admit(self, offer, brief=None, *, read=None, never_dispatched):
        """Normal preflight. Only the sole producer may affirm non-delivery."""
        job = offer["job"]
        answer = self.prepare_context(job, brief, read=read)
        if answer["status"]!="needs_input":
            return answer
        if never_dispatched is not True:
            return answer | {"reservation":"preserved"}
        body = dict(job=job, seq=offer["claim_seq"], receipt=offer["claim_receipt"],
                    never_dispatched=True)
        done = self.handle(dict(version="host-event.v1", project=self.project,
                                id="hold-"+job, type="input-release", body=body))
        return answer | {"transition":done}

    def stage_ticket(self, start, parent, *, reserve_bytes):
        """The normal ticket path takes no material manifest or model from the caller."""
        return self.stage_started(start,None,None,None,parent,reserve_bytes=reserve_bytes)

    def stage_started(self, start, brief, model, read, parent, *, reserve_bytes):
        """After start, do not infer a stopped turn from a local file error."""
        from launcher.cold_handoff import stage
        self._clear()
        q, _ = self.snapshot()
        job = start["job"]["job"]
        row = q.active_rows.get(job)
        need(row and row["state"]=="running" and self._allowed(work_routes.pinned(q,row))
             and (start.get("run") is True or start.get("edit_ready") is True),
             "HOST_RUNNING_REQUIRED")
        j = inspection_flow.job(q,row) if row["role"]=="inspection" else q.job(row)
        packet = self._context(q, row, j, brief)
        if packet["status"]=="ready":
            need(packet==self._context(q, row, start["job"], brief), "HOST_START_CHANGED")
        if brief is None and packet["status"]=="ready":
            if row.get("basis")!=q.basis:
                packet = dict(status="needs_input",fields=["model_basis"])
            else:
                model = q.model.path(q.basis)
                read = self._reader(q,j)
        result = stage(packet,model,read,parent,reserve_bytes=reserve_bytes)
        if result["status"]!="ready":
            fields = result.get("fields") or [result["reason"]]
            self.db.execute("INSERT OR REPLACE INTO questions VALUES (?,?,?)",
                            (self.project,job,json.dumps(fields)))
            return result | {"reservation":"preserved","awaiting_terminal":True}
        self.db.execute("DELETE FROM questions WHERE project=? AND job=?", (self.project,job))
        return result | {"packet":packet}

    def input_failed(self, job, *, terminal=None):
        """After stage failure, accept only the host's normal terminal evidence."""
        if terminal is None:
            need(self.db.execute("SELECT 1 FROM questions WHERE project=? AND job=?",
                                 (self.project,job)).fetchone(), "HOST_QUESTION_REQUIRED")
            self._clear()
            q, _ = self.snapshot()
            row = q.active_rows.get(job)
            need(row and row["state"]=="running", "HOST_RUNNING_REQUIRED")
            return dict(status="needs_input",reservation="preserved",awaiting_terminal=True)
        callback = terminal["terminal" if terminal["kind"]=="native" else "callback"]
        need(callback["job"]==job, "HOST_TERMINAL_JOB")
        event = dict(version="host-event.v1",project=self.project,id="stop-"+job,
                     type="input-fail",body=terminal)
        return self.handle(event)

    def _validate_input(self, q, kind, body):
        if kind=="input-release":
            need(set(body)=={"job","seq","receipt","never_dispatched"}
                 and body["never_dispatched"] is True, "HOST_NONDELIVERY_REQUIRED")
            job = body["job"]
            row = q.active_rows.get(job)
            need(row and row["state"]=="assigned" and row["seq"]==body["seq"]
                 and row["role"] in ("inspection","research","worker")
                 and not durable.row_for_job(q,job) and not row.get("quality_pending")
                 and durable.receipt(q,row)==body["receipt"], "HOST_UNSTARTED_REQUIRED")
        else:
            native = body.get("kind")=="native"
            need(set(body)==({"kind","terminal"} if native else {"kind","observation","callback"})
                 and body["kind"] in ("native","durable"), "HOST_TERMINAL_REQUIRED")
            callback = body["terminal" if native else "callback"]
            job = callback["job"]
            row = q.active_rows.get(job)
            need(row and row["state"]=="running" and callback["operation"]=="fail"
                 and row["role"] in ("inspection","research","worker")
                 and (callback["outcome"] in ("failed","cancelled") if native else
                      body["observation"]["state"]=="not_delivered" or
                      body["observation"]["outcome"] in ("failed","cancelled")),
                 "HOST_FAILED_TERMINAL_REQUIRED")
            grant = q.board["active"].get(job,{}).get("grant")
            payload = callback["payload"]
            need(payload.get("grant")==grant and isinstance(payload.get("reason"),str)
                 and payload["reason"].strip(), "HOST_FAILURE_PAYLOAD")
        need(self.db.execute("SELECT 1 FROM questions WHERE project=? AND job=?",
                             (self.project,job)).fetchone()
             and self._allowed(work_routes.pinned(q,row)), "HOST_QUESTION_REQUIRED")

    def _allowed(self, route):
        return (route["role"] in self.dispatch["native_roles"] if route["mode"]=="native"
                else route["actor"] in self.dispatch["durable_actors"])

    def retry_study(self,q,tip,proof):
        event=dict(version="host-event.v1",project=self.project,type="retry",id="retry-"+proof["job"],
                   body=dict(issue=proof["issue"],seq=proof["seq"],reason="Authorized reassessment with Astra implementation"))
        return self._handle(event,origin=(q,tip),research_clearance=proof)

    def start_offer(self,offer,tip,validate):
        self._clear()
        job,route,model = offer["job"],offer["work_assignment"],offer.get("model")
        need(route["mode"]=="native" and self._allowed(route), "HOST_POLICY")
        class MissingQA(Exception):
            pass

        def check_start(fresh):
            row = fresh.active_rows[job]
            need(row["state"]=="assigned" and row["seq"]==offer["claim_seq"] and
                 durable.receipt(fresh,row)==offer["claim_receipt"] and work_routes.pinned(fresh,row)==route,"WORK_OFFER_CHANGED")
            validate(fresh)
            if not hold_retry.qa_current(fresh,row):
                raise MissingQA
            if model:
                need(hold_retry.request(row)==model==hold_retry.MODEL,"MODEL_UNAVAILABLE")
                fresh._requested_model=model
            # Only fence after all pre-CAS checks pass.
            self.db.execute("INSERT INTO events VALUES (?,?,?,NULL)", (*key,sha(data(offer))))

        # Once start is committed this job is no longer an offer, even after
        # restart or an unknown send. Persist only the uncertain CAS fence.
        key = (self.project,"start-"+job)
        try:
            start = self.session._one("start",dict(job=job,thread=route["thread"]),
                                      expected=tip,precheck=check_start)
        except MissingQA:
            return dict(run=False,reason="hold_qa_required")
        self.db.execute("DELETE FROM events WHERE project=? AND id=?",key)
        return start

    def pending(self):
        # The queue is a fresh view of assignments, never a copy of launch/grant data.
        return self._offers(self.snapshot()[0])

    def _offers(self,q):
        self._clear()
        questions = dict(self.db.execute("SELECT job,fields FROM questions WHERE project=?", (self.project,)))
        offers = []
        for row in q.active_rows.values():
            if row["state"] != "assigned":
                continue
            route = work_routes.pinned(q, row)
            offers.append(dict(job=row["job"], role=row["role"], claim_seq=row["seq"],
                               **({"task":"plan"} if row["role"]=="research" and row.get("study") else {}),
                               **({"model":hold_retry.request(row)} if hold_retry.request(row) else {}),
                               claim_receipt=durable.receipt(q, row), work_assignment=route,
                               status="policy_hold" if not self._allowed(route) else
                               "needs_input" if row["job"] in questions else
                               "quality_capture_required" if row.get("quality_pending") else
                               "awaiting_explicit_start"))
        return sorted(offers, key=lambda r: r["claim_seq"])

    def poll_once(self, read_result, *, never_dispatched=None, approve_review=None):
        """Sole writer. Pull ticket-scoped terminal receipts; absence proves nothing."""
        self._clear()
        q,tip = self.snapshot()
        completed = []
        offers = {o["job"]:o for o in self._offers(q)}
        origin = q,tip
        for row in sorted(q.active_rows.values(), key=lambda r:r["seq"]):
            job = row["job"]
            if row["state"]=="running":
                key = dict(project=self.project,job=job,issue=row["issue"],role=row["role"],
                           event=row.get("event"),row_seq=row["seq"],row_receipt=durable.receipt(q,row))
                if hold_retry.request(row):
                    key["model"]=hold_retry.request(row)
                body = read_result(key)
                if body is None:
                    continue
                callback = body["terminal" if body["kind"]=="native" else "callback"]
                need(callback["job"]==job,"HOST_TERMINAL_JOB")
                event = dict(version="host-event.v1",project=self.project,id="result-"+job,
                             type="terminal",body=body)
                approval = None
                if (approve_review is not None and row["role"]=="review"
                        and callback["operation"]=="finish" and callback["payload"].get("verdict")=="pass"):
                    # Only the trusted host can supply a separate, exact operator decision.
                    approval = sha(data(body))
                    if approve_review(key,approval) is not True:
                        continue
                done = self._handle(event,origin,approved=approval)
            elif (not self.defer_refill and job in offers and row["role"]=="worker" and row.get("ticket_study")
                  and offers[job]["status"]!="policy_hold"):
                confirmed = never_dispatched is not None and never_dispatched(offers[job]) is True
                admission = self.admit(offers[job],never_dispatched=confirmed)
                if "transition" not in admission:
                    continue
                done = admission["transition"]
            else:
                continue
            if done.get("reconcile"):
                return done
            completed.append(done)
            origin = None
        if not completed and not self.defer_refill:
            done = self.refill_once(q, tip)
            if done and done.get("reconcile"):
                return done
            if done:
                origin = None
        return dict(completed=completed, pending=self._offers(q) if origin else self.pending(),
                    provider_invoked=False,launch=False,run=False)

    def refill_once(self, q, tip, *, roles=None, selection=None):
        """At most one new claim, under a subset of the host's own policy."""
        self._clear()
        policy = self.dispatch
        if roles is not None:
            policy = policy | dict(durable_actors=[], native_roles=[
                role for role in policy["native_roles"] if role in roles])
        if not policy["max_steps"] or not (q.outbox_status.get("publishing") or
                                           any(work_routes.choose(q,o,policy) for o in q.eligible)):
            return None
        event = dict(version="host-event.v1",project=self.project,id="tick-"+secrets.token_hex(16),
                     type="poll",body={})
        done = self._handle(event,(q,tip),poll_policy=policy,selection=selection)
        if not done.get("reconcile"):
            self.db.execute("DELETE FROM events WHERE project=? AND id=? AND result IS NOT NULL",
                            (self.project,event["id"]))
        return done

    def run(self, read_result, wait, *, interval=2.0, never_dispatched=None, changes=None,
            approve_review=None, recheck=None):
        """Yield offers to the trusted host. Its wait returns true to stop."""
        need(type(interval) in (float,int) and 0 < interval <= 3600,"HOST_POLL_INTERVAL")
        revision = None
        while True:
            self._clear()
            # Only a trusted, complete change feed can suppress a read. Never
            # infer unchanged inputs from the ledger ref or a single page.
            current,backoff = changes(self.project,revision) if changes else (None,0)
            need(current is None or type(current) is str and current, "HOST_CHANGE_CURSOR")
            need(type(backoff) in (int,float) and 0 <= backoff < float("inf"), "HOST_RETRY_AFTER")
            if backoff or (current is not None and revision==current and not (recheck and recheck())):
                result = dict(skipped="backoff" if backoff else "unchanged",run=False,launch=False)
            else:
                result = self.poll_once(read_result,never_dispatched=never_dispatched,approve_review=approve_review)
                revision = current
            yield result
            if result.get("reconcile") or wait(max(interval,backoff)):
                return

    def handle(self, event):
        """Trusted host events only. Never accept free-form worker commands."""
        return self._handle(event)

    def _handle(self, event, origin=None, *, approved=None, research_clearance=None, study_check=None,
                poll_policy=None, selection=None):
        need(type(event) is dict and set(event) == {"version","project","id","type","body"}
             and event["version"] == "host-event.v1" and event["project"] == self.project
             and durable.ident(event["id"]) and type(event["body"]) is dict, "HOST_EVENT")
        kind, body = event["type"], deepcopy(event["body"])
        need(kind in ("poll","finding","durable-finding","terminal","retry","input-release","input-fail"), "HOST_TYPE")
        arrival = completion.ingress(body) if kind=="terminal" else None
        key = self.project, event["id"]
        checksum = sha(data(event | {"body":body}))
        # Commit a fence before the first possible CAS. A lost reply never implies retry.
        def fence():
            self.db.execute("INSERT INTO events VALUES (?,?,?,NULL)", (*key,checksum))
            self.db.commit()

        self.db.execute("BEGIN IMMEDIATE")
        try:
            old = self.db.execute("SELECT digest,result FROM events WHERE project=? AND id=?", key).fetchone()
            if old:
                need(old[0] == checksum, "HOST_EVENT_CHANGED")
                if old[1] is not None:
                    previous = json.loads(old[1])
                    previous.pop("assigned_job", None)
                    return previous | {"duplicate":True, "notification":None}
            self._clear()
            q, tip = origin or self.snapshot()
            if kind in ("input-release","input-fail"):
                self._validate_input(q,kind,body)
            if kind == "poll":
                need(not body, "HOST_POLL")
            elif kind in ("terminal","input-fail"):
                need("dispatch" not in body, "HOST_POLICY")
                policy = self.dispatch
                if self.defer_refill:
                    policy = policy | {"max_steps":0}
                if approved is not None:
                    need(kind=="terminal" and approved==sha(data(body)), "HOST_REVIEW_BINDING")
                    policy = policy | {"allow_review_pass":True}
                if study_check is not None:
                    need(kind=="terminal" and approved is None and policy["max_steps"]==0,
                         "WORK_STUDY_POLICY")
                    terminal = study_check(q)
                    fence()
                    step = completion._chain(self.session,q,tip,completion.policy(policy,q),
                                             "work_study",dict(terminal=terminal),
                                             reserve_only=True,study_check=study_check)
                else:
                    step = completion.complete(self.session,q,tip,body | {"dispatch":policy},fence=fence,arrival=arrival)
            elif kind == "durable-finding":
                need(body.get("operation") == "report-finding", "HOST_FINDING")
            elif kind == "retry":
                # A held study additionally needs a current operator clearance.
                if "event" in body:
                    r = q.inspections[body["event"]]
                    need(r["state"] == "held" and body.get("sender_stopped") is True, "HOST_RETRY")
                else:
                    r = q.rows[str(body["issue"])]
                    if isinstance(research_clearance,dict):
                        need(research_clearance==hold_retry.eligible(q,r["issue"]),"HOST_HOLD_CLEARANCE")
                    elif research_clearance is None:
                        need(r["state"] == "failed", "HOST_RETRY")
                    else:
                        n = r["issue"]
                        need(r.get("ticket_study") and r["state"]=="held" and r["role"]=="research"
                             and r["released"] and r.get("event")=="finish" and n in q.managed
                             and research_clearance == (q.board["heads"][n],q.info[n]["source"]),
                             "HOST_STUDY_CLEARANCE")
                need(r["seq"] == body["seq"], "HOST_RETRY")
            if kind not in ("terminal","input-fail"):
                fence()
        finally:
            if self.db.in_transaction:
                self.db.rollback()

        reply = dict(duplicate=False, notification=None, provider_invoked=False, launch=False, run=False)
        if kind in ("terminal","input-fail"):
            if step.get("reconcile") or not step["completion_confirmed"]:
                return reply | {"reconcile":True, "reason":step["reason"]}
            if study_check is not None:
                reply["study_receipt"] = terminal["study_receipt"]
            done = step["completion"]
            reply.update(completion_confirmed=True, state=done["state"], seq=done["seq"],
                         released=done.get("released", False))
        elif kind == "input-release":
            fields, = self.db.execute("SELECT fields FROM questions WHERE project=? AND job=?",
                                      (self.project,body["job"])).fetchone()
            payload = dict(job=body["job"],seq=body["seq"],reason=("Required input: "+", ".join(json.loads(fields)))[:4096])
            result = self.session._one("release",payload,expected=tip,
                precheck=lambda fresh:self._validate_input(fresh,kind,body))
            need(result.get("released") and result["state"]=="held", "HOST_RELEASE_REQUIRED")
            reply.update(released=True, state=result["state"], seq=result["seq"])
        elif kind != "poll":
            action = {"finding":"report-finding","durable-finding":"durable-callback","retry":"retry"}[kind]
            def verify_retry(fresh):
                # Owner updates need not move the board ref. Do not consume
                # a stale reassessment decision against a different source.
                if kind=="retry" and "issue" in body:
                    n=str(body["issue"])
                    astra = isinstance(research_clearance,dict)
                    if (n not in fresh.info or fresh.info[n]["source"]!=q.info[n]["source"]
                            or fresh.info[n]["blocked"]
                            or astra and research_clearance!=hold_retry.eligible(fresh,n)):
                        self.db.execute("DELETE FROM events WHERE project=? AND id=? AND result IS NULL",key)
                        raise ValueError("HOST_RETRY_INPUT_CHANGED")
                    if astra:
                        fresh._hold_retry=research_clearance
            result = self.session._one(action, body, expected=tip, precheck=verify_retry)
            if result.get("created_issue"):
                reply["issue"] = result["created_issue"]
                if not result.get("replayed"):
                    reply["notification"] = "issue:" + str(reply["issue"])
            reply["seq"] = result["seq"]
        if kind in ("finding","durable-finding") and result.get("replayed"):
            reply["reason"] = "finding_already_registered"
        elif self.defer_refill and kind not in ("poll","terminal","input-fail"):
            reply["reason"] = "refill_deferred"
        else:
            if kind not in ("terminal","input-fail"):
                if kind != "poll":
                    tip = self.session.last_tip(q.project)
                step = completion.reserve_next(self.session, poll_policy or self.dispatch, tip, selection=selection)
            reply["reason"] = step["reason"]
            if step.get("reconcile"):
                return reply | {"reconcile":True}
            if step.get("claim"):
                reply["assigned_job"] = step["claim"]["job"]
        if kind in ("terminal","input-fail","input-release"):
            job = (body if kind=="input-release" else body.get("terminal") or body["callback"])["job"]
            self.db.execute("DELETE FROM questions WHERE project=? AND job=?", (self.project,job))
        self.db.execute("UPDATE events SET result=? WHERE project=? AND id=?",
                        (data(reply).decode(), *key))
        return reply

    def reconcile_finding(self, event):
        """Trusted sole host after stopping the sender. Never repeat an Issue POST."""
        need(event["project"]==self.project and event["type"]=="finding", "HOST_FINDING")
        key = self.project,event["id"],sha(data(event))
        need(self.db.execute("SELECT 1 FROM events WHERE project=? AND id=? AND digest=? "
                             "AND result IS NULL",key).fetchone(),"HOST_UNRESOLVED_FINDING")
        q,tip = self.snapshot()
        x = event["body"]
        row = q.active_rows.get(x["job"])
        need(row and row["state"]=="running" and row["role"]=="inspection"
             and row["thread"]==x["thread"] and not durable.row_for_job(q,row["job"]),
             "HOST_FINDING_JOB")
        finding, = inspection_flow.finding_rows(q,row,[x["finding"]])
        fid, origin = finding["id"], row["event"]
        record = q.board["stream_v1"][origin][fid]
        if record["state"]=="posting":
            # The core requires exactly one matching owner Issue, then verifies its receipt.
            self.session._one("reconcile-finding",dict(event=origin,id=fid,seq=q.board["seq"]),
                              expected=tip)
            q,_ = self.session.snapshot(expected=self.session.last_tip(q.project))
            record = q.board["stream_v1"][origin][fid]
        need(record["state"]=="created" and record["issue"] in q.board["heads"],
             "HOST_UNRESOLVED_FINDING")
        ack = dict(issue=record["issue"],seq=q.board["seq"],notification=None,duplicate=False,
                   launch=False,run=False,provider_invoked=False,reason="finding_reconciled")
        saved = self.db.execute("UPDATE events SET result=? WHERE project=? AND id=? AND digest=? "
                                "AND result IS NULL",(data(ack).decode(),*key))
        need(saved.rowcount==1,"HOST_RECONCILE_REQUIRED")
        return ack
