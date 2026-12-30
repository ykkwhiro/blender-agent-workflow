"""Project-configured dispatcher. CLI JSON is control data, never execute Issue text."""

import argparse
import json
import re
import secrets
import subprocess
import sys
from copy import deepcopy
from datetime import UTC, datetime
from types import SimpleNamespace

from . import work_routes, plan_inputs, basis, controller, screening, inspection_flow, durable, research_guard, screen_retry, direct_worker
from .api import data, need, sha, unique
from .intake import text
from . import role_inputs, ticket_links, hold_retry
from .issue_store import GitHub, encode, read_records
from .project import load, DEFAULT_PATH
from .scheduler import admit, max_effective
from .ledger import views as ledger_views
from . import review_reservation, promotion, research_evidence, research_intake, tickets
from .capabilities import describe
from adapters import dynamic_vertices as dynamic

DEFAULT = load()
ROLE = {"discovered": "research", "research_wait": "research", "ready": "worker", "review_wait": "review"}
READ_ONLY_ADMISSION_ROLES = {"inspection", "screen", "research"}
ACTIONS = [
    "capabilities",
    "queue",
    "tick",
    "claim-ready",
    "quality-render",
    "quality-ready",
    "resume",
    "start",
    "check",
    "extend",
    "prepare-worker",
    "finish",
    "fail",
    "release",
    "retry",
    "repair",
    "repair-created",
    "register-inspection",
    "register-research-inputs",
    "report-finding",
    "reconcile-finding",
    "reconcile-promotion",
    "migrate-ledger",
    "migrate",
    "rollback",
    *durable.ACTIONS,
]


def discovery(i, project=DEFAULT, previous=None):
    title = i["title"]
    body = i["body"] or ""
    fields = ticket_links.sections(body)
    notes = role_inputs.owner_notes(i, project)
    ticket = ticket_links.ticket(fields,notes) if project.workflow else None
    problem = fields.get("問題","")
    ref = fields.get("参照","")
    plan = fields.get("方針","")
    match = re.match(r"^\[([^\]]+)\]", title)
    priority = project.priorities.get(match.group(1)) if match else None
    holds = {l["name"].casefold() for l in i["labels"]} & {
        "hold",
        "blocked",
        "duplicate",
        "wontfix",
        "保留",
        "停止",
        "重複",
        "in progress",
        "作業中",
    }
    reason = None
    if i["state"] != "open":
        reason = "closed"
    elif (
        (i.get("user") or {}).get("login") != project.owner
        or i.get("locked")
        or i.get("assignees")
        or holds
    ):
        reason = "external_hold"
    elif not (
        re.match(r"^状態[：:]\s*問題発見", body) and priority and problem and ref
    ):
        reason = "needs_triage"
    elif any(len(x) > 4096 for x in (problem, ref, plan)):
        reason = "oversize"
    return {
        "title": title,
        "problem": problem,
        "reference": ref,
        "proposal": plan,
        **({"ticket":ticket} if ticket is not None else {}),
        "priority": priority,
        "latest": notes[-1][:4096] if notes else "",
        "source": ticket_links.source(title,body,notes,previous) if ticket else sha(data([title, body, notes])),
        "blocked": reason,
    }


def description(n, d, project=DEFAULT):
    return {
        "id": project.ticket(n),
        "title": d["title"],
        "problem": d["problem"],
        "area": project.project,
        "condition": " ".join(sorted(set(re.findall(project.condition_pattern, d["problem"]))))
        or "unspecified",
        "state": "research_wait",
    }


def token(x):
    need(
        isinstance(x, str) and re.fullmatch(r"[A-Za-z0-9_.:-]{1,125}", x), "IDENTIFIER"
    )
    return x


def graph_for(grow, tip):
    return {"rows": {grow["id"]: grow}, "tip": tip, "seq": 1}


def reserve(r, project, grant=None, more=None):
    cfg = project.controller_config
    row = {
        "id": project.ticket(r["issue"]),
        "priority": r["priority"],
        "queued": 1,
        "state": "ready",
        "scope": [],
        "resources": [],
    }
    graph = graph_for(row, r["base"])
    controller.compete(graph, cfg)
    if more is None:
        cmd, x = "reserve", {"scope": r["scope"]}
    else:
        row.update(
            state="editing",
            scope=r["scope"],
            resources=r["resources"],
            grant=grant,
            base=r["base"],
        )
        cmd, x = "extend", {"scope": project.scopes_list(more), "grant": grant}
    controller.operate(None, cfg, graph, cmd, project.worker_ids[0], row["id"], x)
    need(row["state"] == "editing", "WAITING")
    r.update(scope=row["scope"], resources=row["resources"])
    return row["grant"]


class Queue:
    def row_locks(self,r):
        if r.get("dynamic"):
            need(r.get("scope")==[dynamic.SCOPE],"DYNAMIC_SCOPE")
            return sorted(dynamic.locks(self.project,r["dynamic"]))
        return self.project.resources_for(r["scope"])
    def row_recorded(self,r):
        if r.get("dynamic"):return dynamic.recorded(self.project,r["dynamic"])
        return self.project.recorded_resources(r["scope"])
    def conflict(self,resources,ignore=None):
        used={k for k,n in self.reserved.items() if n!=ignore}
        req=set(resources)
        if used and "model:exclusive" in req or "model:exclusive" in used or req.intersection(used):return True
        if dynamic.conflicts(self.project,req,used):return True
        # Whole shared Mesh-data dependency conflicts with any coordinate/halo
        # reservation on that mesh, including a dynamically selected point.
        for whole,points in ((req,used),(used,req)):
            for k in whole:
                if k.startswith("block:Mesh:") and any(x.startswith("point:mesh-point:"+k[len("block:Mesh:"):] + ":") for x in points):return True
        return False
    def dyn(self):return self.store.dynamic()
    def __init__(self, store, research_only=False, *, local_host=False):
        self.local_host = local_host
        self.store = store
        self.project = project = getattr(store, "project", DEFAULT)
        self.model = getattr(store, "model", basis.ModelBasis(project))
        self.cfg = project.controller_config
        self.research_only = research_only
        need(not (research_only and project.workflow),"WORKFLOW_REQUIRES_TRUSTED_LOCAL_CONTROLLER")
        self.rev, self.board, self.issues = deepcopy(store.snapshot())
        self.basis = self.model.validate(self.board["basis"])
        if project.hybrid and "geometry_v1" in project.model:
            # Stored in the same CAS as the independently passed basis. Never trust worker input.
            self.model.protected = self.board.get("protected",project.model["geometry_v1"]["protected"])
            need(re.fullmatch("[0-9a-f]{64}",self.model.protected), "INVALID_GUARD")
        self.rows, self.missing = read_records(self.board, self.issues, project)
        if self.board["version"] in (3,4):
            need(self.board["project"]==project.identity,"CONFIG_MISMATCH")
        self.pending_promotion = promotion.pending(self)
        self.legacy = self.board["version"] == 2
        if self.legacy:
            need(project.v2_compatible, "MIGRATION_NOT_CONFIGURED")
            old = self.board["active"]
            self.active = {old["job"]: old} if old else {}
        else:
            need(self.board["version"] in (3, 4) and self.board["project"] == project.identity, "CONFIG_MISMATCH")
            self.active = self.board["active"]
        need(isinstance(self.active, dict), "INCONSISTENT_JOB")
        held = {r["job"]: r for r in self.rows.values() if r["state"] in ("assigned", "running")}
        need(len(held) == sum(r["state"] in ("assigned", "running") for r in self.rows.values())
             and set(held) == set(self.active) and all(
            key == a["job"] == held[key]["job"] and a["issue"] == held[key]["issue"]
            and ((held[key]["role"] == "worker" and not direct_worker.planning(held[key])) == ("grant" in a))
            and (not direct_worker.planning(held[key]) or (project.workflow and held[key]["role"]=="worker"
                 and held[key].get("scope")==[] and held[key].get("resources")==[]
                 and direct_worker.screen_valid(self,held[key])))
            for key, a in self.active.items()
        ), "INCONSISTENT_JOB")
        running_threads = [r["thread"] for r in held.values() if r["state"] == "running"]
        need(len(running_threads) == len(set(running_threads)), "THREAD_BUSY")
        self.inspections=inspection_flow.validate(self)
        self.active_rows = held|{r["job"]:r for r in self.inspections.values() if r["state"] in ("assigned","running")}
        need(len(self.active_rows)==len(held)+sum(r["state"] in ("assigned","running") for r in self.inspections.values()),"INSPECTION_JOB_COLLISION")
        threads=[r["thread"] for r in self.active_rows.values() if r["state"]=="running"]
        need(len(threads)==len(set(threads)),"THREAD_BUSY")
        durable.validate(self)
        self.reserved={}
        if project.component:
            for n,row in self.rows.items():
                if (row.get("role")=="worker" and not direct_worker.planning(row) and row.get("state") in ("assigned","running","review_wait")
                        or row.get("role")=="review" and row.get("state") in ("assigned","running","review_wait")):
                    if review_reservation.released(self, row):
                        continue
                    resources=self.row_locks(row)
                    need(row["resources"]==self.row_recorded(row),"RESERVATION_CORRUPT")
                    need(not self.conflict(resources),"RESERVATION_OVERLAP")
                    self.reserved.update({x:n for x in resources})
        single = bool(project.cfg.get(research_intake.FLAG) and not self.legacy)
        self.archived = {n for n,i in self.issues.items() if single and
                         (i["state"]=="closed" or self.rows.get(n,{}).get("state") in ("duplicate","reviewed"))}
        # Recovery and live reservations always remain visible to the operator.
        self.archived.difference_update(r["issue"] for r in self.active_rows.values())
        self.archived.difference_update(self.reserved.values())
        if self.pending_promotion:
            self.archived.discard(self.pending_promotion["issue"])
        self.managed = {n:r for n,r in self.rows.items() if n not in self.archived}
        self.info = ticket_links.TicketIndex(self,discovery)
        self.sources = self.info.sources
        self.outbox_hidden,self.outbox_status=inspection_flow.publication_state(self) if project.workflow else (set(),{})
        self.options = []
        self.blocked = {}
        seen = {}
        # Already tracked items precede fresh ones when choosing the canonical issue.
        for n in sorted(self.issues, key=lambda k: (k not in self.rows, int(k))):
            if n not in self.rows and any(
                (c.get("user") or {}).get("login") == project.owner
                and c["body"].startswith(project.record_marker)
                for c in self.issues[n]["notes"]
            ):
                raise ValueError("ORPHAN_RECORD " + n)
            if n in self.archived:
                continue
            d = self.info[n]
            r = self.rows.get(n, {})
            state = r.get("state", "discovered")
            reason = d["blocked"] or ("inspection_receipt_pending" if n in self.outbox_hidden else None)
            if state not in ROLE and not (project.workflow and state=="screened"):
                reason = reason or state
            if single and (d["blocked"]=="closed" or state in ("duplicate","reviewed")):
                self.blocked[n]=d["blocked"] or state
                continue
            if project.workflow and not screen_retry.cached_valid(self,n,r):
                if (project.cfg.get("direct_worker_v1") and state in ("ready","screened","discovered","research_wait")
                        and r.get("screen_actor") and not direct_worker.canonical_valid(self,r)):
                    # A truly reopened/invalid canonical requires fresh screen,
                    # not indefinite ready blocking or stale edit authority.
                    state="discovered"
                else:reason=d["blocked"] or "screen_retry_proof_invalid"
            if project.workflow and state in ("screened","research_wait") and not screen_retry.usable(self,n,r):state="discovered"
            if project.workflow and state=="ready" and not r.get("screen_actor") and not r.get("ticket_study"):state="discovered"
            if self.board["version"] == 4 and state == "review_wait" and r["source"] != d["source"]:
                reason = "changed_after_edit"
            elif state == "review_wait" and not direct_worker.dependencies_current(self, r):
                reason = "changed_after_edit"
            if r and r["source"] != d["source"] and state == "ready":
                if r.get("planning_basis"):state="discovered"
                else:reason = "changed_after_research"
            # Drained v3 records may be reused, but v3 ready plans have no
            # tested operation-type/scope contract for component editing.
            if project.component and state=="ready" and not r.get("requested_types"):
                state="discovered"
            if state in ("ready", "review_wait") and r.get("basis") != self.basis:
                if state == "ready":
                    state = "discovered"
                elif not project.component or project.whole(r.get("scope")):
                    reason = "review_base_mismatch"
            # A conflict-waited direct plan is already prepared. Reuse it
            # unchanged if the exact basis and linked dependencies still agree;
            # unrelated Issue transitions do not force repeated screening/planning.
            if not reason and state=="ready" and r.get("planning_basis") and not direct_worker.ready_valid(self,r):
                state="screened" if direct_worker.canonical_valid(self,r) else "discovered"
            if not reason and state=="ready" and not plan_inputs.current(self,r):
                state="screened" if project.workflow and screen_retry.usable(self,n,r) else "discovered"
            if not reason and project.component and state=="ready":
                if self.conflict(self.row_locks(r)):
                    reason="reservation_conflict"
            signature = None if project.workflow else screening.key(description(n, d, project))
            if not project.workflow and not reason and state == "discovered" and signature in seen:
                reason = "duplicate_of:" + seen[signature]
            if not project.workflow and d["blocked"] is None and state != "duplicate":
                seen.setdefault(signature, n)
            if reason:
                self.blocked[n] = reason
            else:
                planning = bool(not single and "ticket" not in d and project.cfg.get("direct_worker_v1") and state in ("screened","discovered")
                             and direct_worker.canonical_valid(self,r) and r["source"]==d["source"]
                             and not r.get("screen_revalidate_required")
                             and not r.get("research_required"))
                self.options.append(
                    {
                        "issue": n,
                        "role": ("research" if single and state in ("discovered","screened") else "worker" if planning else "screen" if project.workflow and state in ("screened","discovered") and (not screen_retry.usable(self,n,r) or project.cfg.get("direct_worker_v1") and (r.get("screen_revalidate_required") or not direct_worker.canonical_valid(self,r))) else "research" if state=="screened" else ROLE[state]),
                        "priority": d["priority"],
                        "title": d["title"],
                    } | ({"planning":True} if planning else {})
                )
        for r in self.inspections.values():
            if r["state"]=="waiting":self.options.append(dict(issue=r["issue"],role="inspection",priority=0,title="Inspect "+r["perspective"],event=r["event"]))
        self.options.sort(
            key=lambda o: (
                o["role"] != "review",
                o["priority"],
                o["role"] != "worker",
                -int(o["issue"]) if o["issue"].isdigit() else 0,
            )
        )
        # Keep intake FIFO within a priority, including direct research intake.
        # A research or worker slot interleaved with them keeps its rank.
        screens = {}
        initial = "research" if single else "screen"
        for option in self.options:
            if option["role"] == initial:
                screens.setdefault(option["priority"], []).append(option)
        for index, option in enumerate(self.options):
            if option["role"] == initial:
                self.options[index] = screens[option["priority"]].pop()
        research_intake.index(self)
        self.ready_count = sum(o["role"] == "worker" and not o.get("planning") for o in self.options)
        self.eligible = admit(project, self.options, self.active_rows.values(),
                              self.ready_count, role="research" if research_only else None)
        if self.pending_promotion or self.outbox_status.get("hard_block") or self.outbox_status.get("completed_unregistered"):self.eligible=[]
        elif self.outbox_status.get("publishing") and self.board.get("outbox_prefer_claim"):
            # One pipeline admission after each receipt. Keep priority ranking
            # within a role, but fill an available edit/review lane before
            # opening another screen; downstream research gets next chance.
            depth={"review":0,"worker":1,"research":2,"screen":3,"inspection":4}
            self.eligible.sort(key=lambda o:depth[o["role"]])
        work_routes.admit(self)

    def research(self, n, cohort=None):
        d = self.info[n]
        r = description(n, d, self.project)
        g = {"seq": int(n), "tip": self.basis["commit"], "rows": {}}
        controller.operate(
            None,
            self.cfg,
            g,
            "discover",
            "inspection",
            self.project.ticket(n),
            {k: r[k] for k in ("problem", "area", "condition", "title")}
            | {"reference": d["reference"], "priority": d["priority"]},
        )
        keys = self.info if cohort is None else cohort
        for k in keys:
            if k in self.info and k != n and k not in self.outbox_hidden:
                v = self.info[k]
                g["rows"][self.project.ticket(k)] = description(k, v, self.project) | {
                    "state": "resolved" if v["blocked"] == "closed" or self.project.workflow and self.rows.get(k,{}).get("state")=="reviewed" else "duplicate" if self.project.workflow and self.rows.get(k,{}).get("state")=="duplicate" else "external_hold" if self.project.workflow and v["blocked"] else "research_wait"
                }
        view = SimpleNamespace(**g, legacy=[])
        item = g["rows"][self.project.ticket(n)]
        return view, item, screening.compare(view, item)

    def job(self, r):
        n = r["issue"]
        out = {
            k: r[k]
            for k in (
                "job",
                "issue",
                "role",
                "scope",
                "priority",
                "base",
                "plan",
                "evidence",
                "candidate",
                "result",
                "researcher",
                "retry_reason",
                "worker",
                "changed",
                "resources",
                "requested_types",
            )
            if k in r
        }
        out.update(
            url=f"https://github.com/{self.project.repository}/issues/{n}",
            input_data=self.info[n],
            allowed_scopes=sorted(self.project.scopes),
            branch=self.project.branch(r["job"]),
            auto_merge=False,
            model_sha256=r.get("basis", self.basis)["model_sha256"],
            allow_edit=(r["role"] == "worker" and not direct_worker.planning(r) and r.get("state") == "running"),
            base_branch=r.get("basis", self.basis)["branch"],
            callback={"action": "start", "job": r["job"], "requires": ["thread"]},
            finish_fields={
                "screen": ["comparison", "verdict", "target", "reason"],
                "research": [
                    "comparison",
                    "verdict",
                    "reason",
                    "reference",
                    "method",
                    "scope",
                ],
                "worker": [
                    "grant",
                    "base",
                    "changed",
                    "result",
                    "evidence",
                    "candidate",
                ],
                "review": ["verdict", "result"],
            }[r["role"]],
            model_edits_require_grant=True,
        )
        if r["role"] in ("research","worker"):
            if hold_retry.FIELD in r:
                out["hold_reason"]=r[hold_retry.FIELD]["reason"]
            role_inputs.describe(self, r, out)
        if direct_worker.planning(r):
            return direct_worker.contract(self,r,out)
        if self.project.component:
            if self.project.hybrid:
                out["allowed_scopes"].append("whole_blend")
                out["protected"] = getattr(self.model,"protected",None)
            if self.project.whole(r.get("scope")):
                out["strategy"]="whole_blend"
                out["exclusive"]=True
                if r["role"]=="review":
                    if r.get("quality_pending"):out["quality_pending"]=True
                    if r.get("quality_receipt"):
                        out["quality_receipt"]=r["quality_receipt"];out["quality_receipt_sha256"]=sha(data(r["quality_receipt"]))
                    out["pass_fields"]=["base","candidate"]
                    out["branch"]=r["candidate"]["branch"]
                if "candidate_guard" in r:
                    out["candidate_guard"]=r["candidate_guard"]
                return out
            out["strategy"]="typed_blender_v1"
            if self.project.model.get("dynamic_v1"):
                out["allowed_scopes"].append(dynamic.SCOPE)
                if r["role"]=="research":
                    out["dynamic_request_contract"]=dynamic.contract(self.project)
            if r["role"]=="research":
                out["finish_fields"]+=["operation_types"]
                out["supported_operation_types"]=sorted({s["type"] for s in self.project.model["resources"].values()})
                if self.project.model.get("dynamic_v1"):out["supported_operation_types"]=sorted(set(out["supported_operation_types"])|{"mesh_vertex","shape_key"}|({"color"} if self.project.model["dynamic_v1"].get("allow_color") else set()))
                if self.project.hybrid:
                    out["supported_operation_types"].append("whole_blend")
            if r["role"]=="worker":
                out["finish_fields"]=["grant","base","patch","result","evidence"]
                if r.get("dynamic"):
                    out["strategy"]="dynamic_vertices_v1"
                    out["dynamic_plan"]=r["dynamic"]
                else:out["resources_spec"]={k:self.project.model["resources"][k] for scope in r["scope"] for k in self.project.scopes[scope]}
                out["worker_artifact"]="typed intent log via python -m studio.delta_cli proposal or projected extract; no .blend uploads"
            if r["role"]=="review":
                out["patch_sha256"]=r["patch_sha256"]
        if r["role"] == "review":
            if r.get("quality_pending"):out["quality_pending"]=True
            if r.get("quality_receipt"):
                out["quality_receipt"]=r["quality_receipt"];out["quality_receipt_sha256"]=sha(data(r["quality_receipt"]))
            out["pass_fields"] = ["base", "candidate"]
            out["branch"] = r["candidate"]["branch"] if r.get("candidate") else None
        if r["role"] == "research":
            if research_evidence.active(r):
                job = research_evidence.describe(self, r, out)
                if r.get("study"):
                    job["study"] = r["study"]
                return job
            if r["job"]=="preview" and (self.project.cfg.get(research_intake.FLAG)
                    or n in self.sources or research_evidence.REGISTRY in self.board):
                if self.project.cfg.get(research_intake.FLAG):
                    out["finish_fields"].remove("comparison")
                out["finish_fields"].append(research_evidence.FIELD)
                return dict(out, prior_plan=r.get("prior_plan"), prior_basis=r.get("prior_basis"),
                            research_contract={"mode": research_evidence.MODE, "preview": True})
        if r["role"] in ("research","screen"):
            _, _, comp = self.research(n,r.get("comparison_issues"))
            related = re.findall(
                r"#([0-9]+)", self.issues[n]["body"] + " " + self.info[n]["latest"]
            )
            order = list(
                dict.fromkeys(related + [c["id"][len(self.project.ticket_prefix):] for c in comp["candidates"][:6]])
            )
            dependency_contract=research_guard.contract(r)
            if dependency_contract:
                order=dependency_contract["presented"]
            out.update(
                screen_match=r.get("match"), screen_related=r.get("related"),
                prior_plan=r.get("prior_plan"),
                prior_basis=r.get("prior_basis"),
                comparison=r["comparison"] if dependency_contract else comp["snapshot"],
                comparison_candidates=comp["candidates"] if r["role"]=="screen" else [],
                compare_issues={
                    k: self.info[k]["title"] for k in order if k in self.info and k != n and k not in self.outbox_hidden
                },
            )
            if dependency_contract:
                from . import research_finish
                out["research_dependency_contract"]=dependency_contract
                out.update(research_finish.template(out,dependency_contract))
        return out

    def status(self, allowed_roles=None):
        out = self._status(allowed_roles)
        plan = self.pending_promotion
        if plan:
            n = plan["issue"]
            out.update(status="needs_repair", next=None, queue=[], reconcile=True,
                       pending_promotion=plan, base=plan["previous"]["commit"],
                       basis=plan["previous"], basis_updated_at=plan["previous_at"])
            out.pop("normal_next",None)
            out["blocked"][n] = "promotion_unconfirmed"
            if "tickets" in out:out["tickets"][n]["status"] = "blocked"
            out["inspection_events"] = [e for e in out.get("inspection_events",[])
                                         if e["basis"] != plan["candidate"]]
        return out

    def _status(self, allowed_roles=None):
        eligible = self.eligible if allowed_roles is None else [o for o in self.eligible if o["role"] in allowed_roles]
        blocked = self.legacy or self.missing or self.outbox_status.get("hard_block") or self.outbox_status.get("completed_unregistered")
        waiting = [o for o in self.route_waiting if allowed_roles is None or o["role"] in allowed_roles]
        jobs = []
        effective=promotion.effective_basis(self)
        quality_rows=[r for r in self.managed.values() if r.get("quality_receipt")
                      and (r["state"]!="reviewed" or promotion.publishable(self,r)) and r.get("state") in ("assigned","running","reviewed","held")]
        evidence=max(quality_rows,key=lambda r:r["seq"]) if quality_rows else None
        promoted=[r for r in self.rows.values() if r.get("state")=="reviewed" and r.get("candidate")==self.basis]
        basis_updated_at=self.board.get("basis_updated_at") or (max(promoted,key=lambda r:r["seq"]).get("at") if promoted else None)
        for r in sorted(self.active_rows.values(), key=lambda a: a["seq"]):
            row = {k: r.get(k) for k in
                   ("job", "issue", "role", "thread", "state", "scope", "at", "event")}
            if r["state"]=="assigned" and self.project.cfg.get("durable_endpoints_v1"):row["claim_seq"]=r["seq"];row["claim_receipt"]=durable.receipt(self,r)
            if r.get("quality_pending"):row["quality_pending"]=True
            if direct_worker.planning(r):row.update(planning=True,allow_edit=False)
            row["input_changed"] = self.info[r["issue"]]["source"] != r["source"] if r["role"]!="inspection" else False
            row["blocked"] = self.info[r["issue"]]["blocked"] if r["role"]!="inspection" else None
            row["base_stale"] = r.get("basis") != effective
            jobs.append(row)
        return {
            "version": 2,
            "board_version": self.board["version"],
            **({"ticket_progress": tickets.describe(self)} if self.project.cfg.get(research_intake.FLAG) else {}),
            **(ledger_views(self.board, self.archived) if self.board["version"] == 4 else {}),
            "repo": self.project.repository,
            "project":self.project.identity,
            **({"quality_evidence":{"receipt":evidence["quality_receipt"],"receipt_sha256":sha(data(evidence["quality_receipt"])),"state":evidence["state"],"at":evidence["at"]}} if evidence else {}),
            "base": self.basis["commit"],
            "basis": self.basis,
            "basis_updated_at":basis_updated_at,
            "seq": self.board["seq"],
            "max_workers": self.project.capacity["worker"],
            "capacities": self.project.capacity,
            "configured_max": self.project.total_limit,
            "effective_max": max_effective(self.project),
            "ready_backlog": {"count": self.ready_count, "limit": self.project.ready_backlog},
            "launch": False, "run": False,
            "active": jobs[0] if len(jobs) == 1 else None,
            "active_jobs": jobs,
            "status": "needs_repair" if self.missing or self.outbox_status.get("hard_block") or self.outbox_status.get("completed_unregistered") else "migration_required" if self.legacy
                      else "available" if eligible else "waiting_for_work_route" if waiting else "busy" if jobs else "idle",
            **({"waiting_for_work_route":waiting} if waiting else {}),
            "next": None if blocked or not eligible else eligible[0],
            **({"allowed_roles": sorted(allowed_roles), "normal_next": None if blocked or not self.eligible else self.eligible[0]} if allowed_roles is not None else {}),
            "queue": self.options,
            **({"canonical_evidence": receipts} if (receipts := research_intake.by_canonical(self)) else {}),
            **({"inspection_events":list(self.inspections.values()),"outbox":self.outbox_status,
                "stream_pending":[{"event":event,"id":k} for event,fs in self.board.get("stream_v1",{}).items()
                                  for k,f in fs.items() if f["state"]=="posting"]} if self.project.workflow else {}),
            "blocked": self.blocked,
            "records": {n: {k: r.get(k) for k in ("seq", "state", "event", "job",
                         "role", "reason", "verdict","match","related","screen_actor")} for n, r in self.managed.items()},
        }

    def migrate(self, cmd, x):
        if self.rev:durable.verify_migration_history(self.store,(self.rev,self.board,self.issues))
        need(cmd != "rollback" or not durable.records(self), "DURABLE_RUNTIME_REQUIRES_V3")
        need(not self.research_only and self.project.v2_compatible, "MIGRATION_NOT_CONFIGURED")
        need(x.get("seq") == self.board["seq"] and not self.active and not self.missing,
             "MIGRATION_REQUIRES_DRAINED_STATE")
        need((cmd == "migrate") == self.legacy, "MIGRATION_VERSION")
        b = self.board
        b["seq"] += 1
        b["transition"] = secrets.token_hex(16)
        if cmd == "migrate":
            b.update(version=3, project=self.project.identity, active={})
        else:
            b.pop("project")
            b.update(version=2, active=None)
        # No Issue is changed, all heads / pending receipt / basis preserved.
        self.store.authorize()
        self.store.commit(self.rev, b)
        return {"version": 2, "board_version": b["version"], "seq": b["seq"],
                "migrated": cmd == "migrate", "rolled_back": cmd == "rollback",
                "launch": False, "run": False, "poll": False}

    def save(self, r, event, reply):
        dependency = getattr(self,"_whole_dependency",None)
        if r["state"] == "reviewed" and self.project.whole(r.get("scope")):
            if dependency:
                target,plan=dependency
                need(event=="finish" and plan["job"]==r["job"] and plan["reviewer"]==r["thread"]
                     and plan["candidate"]==r["candidate"] and plan["basis"]==self.basis
                     and plan["source_identity"]==self.project.identity and plan["target_identity"]==target.identity
                     and plan["expected_ref"]==self.rev and plan["seq"]==self.board["seq"],
                     "DEPENDENCY_TRANSITION_STALE")
                r["dependency_transition"]={k:plan[k] for k in
                    ("plan_sha256","source_identity","target_identity","source_config","target_config",
                     "expected_ref","approval_reference","changes","history","quality_receipt_sha256")}
                r["dependency_transition"]["previous_fields"]=plan["previous_fields"]
                r["dependency_transition"]["model_proof_sha256"]=sha(data(plan["proof"]))
                r["dependency_transition"]["added_ids"]=plan["proof"]["added_ids"]
                r["dependency_transition"]["new_attributes"]=plan["proof"]["new_attributes"]
            else:
                # A whole worker may change a material, but an ordinary
                # promotion must not install an unusable typed dependency
                # configuration. Additional material dependencies require an
                # explicit paired model/config review migration.
                mats=[k for k,s in self.project.model["resources"].items() if s["type"]=="material"]
                if mats:
                    from .whole_dependency_migration import probe
                    probe(self.project,self.model,r["candidate"],selectors_only=True)
        b = self.board
        b["seq"] += 1
        # Same thread, callback, and clock tick must still yield sibling commits.
        b["transition"] = secrets.token_hex(16)
        n = r["issue"]
        r.update(event=event, seq=b["seq"], at=datetime.now(UTC).isoformat())
        if isinstance(reply.get("job"),dict) and direct_worker.planning(r):
            reply["job"]["expected_seq"]=r["seq"]
        durable.on_transition(self,r,event,reply)
        body = encode(r, self.project)
        need(len(body) < 60000, "RECORD_TOO_LARGE")
        b["heads"][n] = sha(body.encode())
        if b["version"] == 4:
            from .ledger import append
            append(b, r, self.project)
        else:
            b["pending"] = {"issue": n, "body": body}
        self.store.authorize()
        if event in ("duplicate_exact", "claim", "start", "extend", "resume", "finish","intake","quality_ready","worker_prepared","planning_wait","worker_research","planning_hold"):
            self.store.verify_input(n, self.issues[n], r["basis"] if self.project.component and r["role"]=="worker" else self.basis, metadata_only=r["role"] in ("research","screen"))
        if r.get("planning_basis") and r.get("state") in ("running","review_wait","reviewed"):
            need(direct_worker.proof_valid(self,r),"SCREEN_RETRY_PROOF_INVALID")
        if r.get("candidate") and (r["state"] in ("review_wait", "reviewed")
                or r.get("role") == "review" and event in ("claim", "start", "resume","quality_ready")):
            self.store.verify_candidate(r["candidate"], self.basis)
            if self.project.whole(r.get("scope")) and r["state"] in ("review_wait","reviewed"):
                self.store.delta().verify_whole_texts(self.basis,r["candidate"])
        if r.get("role")=="review" and self.project.cfg.get("quality_v1") and event in ("claim","start","resume","finish","quality_ready"):
            if r.get("quality_pending"):
                need(event in ("claim","resume") and r["state"]=="assigned" and not r.get("quality_receipt")
                     and not reply.get("launch") and not reply.get("run"),"QUALITY_CAPTURE_PENDING")
            else:
                from .quality import check
                check(self.project,r.get("quality_receipt"),self.basis,r["candidate"],r["job"])
        if r["state"] in ("review_wait","reviewed") and isinstance(self.store,GitHub):
            # Staging an artifact or verifying quality may take time. Pin
            # live dependencies after that work and again after the CAS.
            latest=Queue(self.store)
            need(latest.rev==self.rev and plan_inputs.current(latest,r),"PRE_CAS_PLAN_DRIFT")
        if r["state"] == "reviewed":
            # One fast-forward publishes the inspection, next input and slot release.
            if self.project.whole(r.get("scope")) and "geometry_v1" in self.project.model:
                need(self.store.delta().whole_guard(r["candidate"]) == r["candidate_guard"],"GUARD_CHANGED")
                b["protected"] = r["candidate_guard"]
            if dependency:
                from . import same_ref
                need(getattr(self,"_host_review",False),"DEPENDENCY_VERIFIED_HOST_REQUIRED")
                self._publication_store=GitHub(True,dependency[0])
                self._publication_store.authorize()
                b.pop(same_ref.FIELD,None)
                b["project"]=dependency[0].identity
                reply["project"]=b["project"]
            if b["version"]==4 or getattr(self,"_host_review",False):
                promotion.stage(self,n)
            b["basis"] = r["candidate"]
            b["basis_updated_at"]=r["at"]
            inspection_flow.append_events(b,self.project,b["basis"])
            reply.update(advanced=True, basis=b["basis"], adopted=False, merged=False)
        try:
            writer=getattr(self,"_publication_store",self.store)
            self._published_rev=writer.commit(self.rev, b)
            if b["version"] != 4:
                writer.post(n, body)
        except (ValueError, OSError, RuntimeError, KeyError, TypeError, subprocess.TimeoutExpired) as exc:
            if not reply.get("advanced") or not b.get("basis_review_v1"):
                raise
            raise PostCommitUnknown(dict(error="PROMOTION_CAS_UNCERTAIN: "+str(exc),
                launch=False,run=False,confirmed=False,unknown=True,reconcile=True)) from exc
        return {
            "version": 2,
            "launch": False,
            "run": False,
            "seq": b["seq"],
            "job_id": r["job"],
            "issue": n,
            "state": r["state"],
            "event": event,
        } | reply

    def end(self, r, state, event):
        if r.get("role")=="research":
            r.pop("research_guard",None)
            r.pop("research_inputs",None)
        del self.board["active"][r["job"]]
        retain=self.project.component and state=="review_wait"
        if retain and review_reservation.prove(self, r):
            retain=False
        r.update(state=state, resources=r.get("resources",[]) if retain else [], released=not retain)
        return self.save(r, event, {"released": not retain, "poll": True})

    def prepare_quality(self,r):
        self.store.authorize()
        self.store.verify_candidate(r["candidate"],self.basis)
        r.pop("quality_receipt",None)
        r.pop("quality_pending",None)
        if self.project.cfg.get("quality_async_v1"):
            r["quality_pending"]=True
            return
        r["quality_receipt"]=self.store.quality_capture(r["job"],self.basis,r["candidate"])

    def quality_reply(self,r):
        if r.get("quality_pending"):
            return {"quality_render":True,"quality_pending":True,"poll":True,
                    "launch":False,"run":False,"job":self.job(r)}
        return {"launch":True,"job":self.job(r)}

    def quality_action(self,cmd,x):
        from .quality_async import publish,load
        need(set(x)=={"job"},"QUALITY_ACTION_FIELDS")
        r=self.active_rows.get(x["job"])
        need(r and r["role"]=="review" and r["state"]=="assigned" and r.get("quality_pending") is True
             and not r.get("quality_receipt"),"QUALITY_JOB_NOT_PENDING")
        need(direct_worker.dependencies_current(self,r), "STALE_DIRECT_WORKER_PLAN")
        need(r["basis"]==self.basis and r["base"]==self.basis["commit"],"STALE_BASE")
        need(r["source"]==self.info[r["issue"]]["source"] and not self.info[r["issue"]]["blocked"],"INPUT_CHANGED_OR_HELD")
        self.store.authorize()
        self.store.verify_input(r["issue"],self.issues[r["issue"]],self.basis)
        self.store.verify_candidate(r["candidate"],self.basis)
        if cmd=="quality-render":
            # No board/Issue mutations on this entire path. The writer remains free.
            receipt=self.store.quality_capture(r["job"],self.basis,r["candidate"])
            from .quality import check
            check(self.project,receipt,self.basis,r["candidate"],r["job"])
            digest=publish(self.project,receipt)
            return {"job_id":r["job"],"captured":True,"receipt_sha256":digest,"launch":False,"run":False}
        # Caller cannot supply a receipt, file or chosen image. Read trusted private spool.
        r["quality_receipt"]=load(self.project,r["job"],self.basis,r["candidate"])
        r.pop("quality_pending",None)
        return self.save(r,"quality_ready",{"launch":True,"job":self.job(r),"work_assignment":work_routes.pinned(self,r)})

    def select_ready(self, x):
        """Select one admitted worker without modifying the scheduler or other rows."""
        need(not self.research_only, "RESEARCH_ONLY")
        need(set(x) == {"issue", "expected_seq", "expected_head", "reason"},
             "CLAIM_READY_FIELDS")
        issue = x["issue"]
        need(type(issue) in (str, int) and re.fullmatch(r"[1-9][0-9]*", str(issue)),
             "CLAIM_READY_ISSUE")
        n = str(issue)
        need(type(x["expected_seq"]) is int and x["expected_seq"] == self.board["seq"],
             "STALE_SELECTION_SEQ")
        head = x["expected_head"]
        need(isinstance(head, str) and re.fullmatch("[0-9a-f]{64}", head)
             and head == self.board["heads"].get(n), "STALE_SELECTION_HEAD")
        reason = text(x["reason"])
        row = self.rows[n]
        need(row["state"] == "ready" and not row.get("quality_pending")
             and row.get("basis") == self.basis, "NOT_READY_WORKER")
        if any(o["role"]=="worker" and o["issue"]==n for o in self.route_waiting):
            return None, None
        for rank, option in enumerate(self.eligible, 1):
            if option["role"] == "worker" and option["issue"] == n:
                first = self.eligible[0]
                need(first["role"] == "worker", "NOT_WORKER_TURN")
                return option, dict(action="claim-ready", reason=reason, issue=n,
                                    expected_seq=x["expected_seq"], expected_head=head,
                                    priority=option["priority"], normal_rank=rank,
                                    normal_first=first["issue"], normal_priority=first["priority"])
        raise ValueError("INELIGIBLE_WORKER")

    def verify_snapshot(self):
        ref, board, issues = self.store.snapshot()
        need((ref, board) == (self.rev, self.board), "SNAPSHOT_CHANGED")
        if issues != self.issues:
            from .ledger import same_with_display
            need(same_with_display(self.issues, issues, board, self.project), "SNAPSHOT_CHANGED")

    def handle(self, cmd, x):
        if cmd == "reconcile-promotion":
            return promotion.recover(self,x)
        need(not self.pending_promotion or cmd in ("queue","durable-status")
             or (cmd=="repair" and self.missing and self.board["version"]==3), "PROMOTION_RECONCILE_REQUIRED")
        if cmd in durable.ACTIONS:return durable.handle(self,cmd,x)
        durable.guard(self,cmd,x)
        if self.project.cfg.get(research_intake.FLAG) and cmd in ("start","resume"):
            need(self.active_rows.get(x.get("job"),{}).get("role") != "screen" and
                 not research_intake.initial(self.active_rows.get(x.get("job"),{})),
                 "SCREEN_ASSIGNMENT_RECONCILE")
        pinned_route = work_routes.check(self,cmd,x)
        allowed_roles = None
        if "allowed_roles" in x:
            roles = x["allowed_roles"]
            need(cmd in ("queue", "tick") and set(x) == {"allowed_roles"},
                 "ROLE_FILTER_ACTION")
            need(type(roles) is list and roles and all(type(r) is str and
                 r in READ_ONLY_ADMISSION_ROLES and r in self.project.roles for r in roles)
                 and len(set(roles)) == len(roles), "ROLE_FILTER")
            need(not self.research_only or roles == ["research"], "RESEARCH_ONLY")
            allowed_roles = set(roles)
        eligible = self.eligible if allowed_roles is None else [o for o in self.eligible if o["role"] in allowed_roles]
        if cmd == "queue":
            out = self.status(allowed_roles)
            if out["next"] and out["next"]["role"] == "inspection":
                changes, _ = inspection_flow.replacements(self, out["next"]["event"])
                if out["next"]["event"] in changes:
                    out["supersede_on_tick"] = changes
            if out["next"] and out["next"]["role"] == "worker":
                out["ready_heads"] = {o["issue"]: self.board["heads"][o["issue"]]
                                      for o in self.eligible if o["role"] == "worker" and not o.get("planning")}
            if out["next"] and out["next"]["role"] == "research":
                n = out["next"]["issue"]
                r = self.rows.get(n, {})
                out["preview"] = self.job({
                    "issue": n, "role": "research", "job": "preview",
                    "base": self.basis["commit"], "priority": self.info[n]["priority"],
                    "prior_plan": r.get("plan"), "prior_basis": r.get("basis"),
                })
            return out
        if cmd == "migrate-ledger":
            from .ledger import migrate
            return migrate(self,x)
        if cmd in ("migrate", "rollback"):
            need(self.board["version"] != 4, "LEDGER_DOWNGRADE")
            return self.migrate(cmd, x)
        if cmd == "repair-created":
            from .receipt_repair import repair
            return repair(self,x)
        if cmd == "repair":
            need(self.missing and x["seq"] == self.board["seq"], "NO_MATCHING_PENDING_EVENT")
            if self.research_only:
                need(self.rows[self.missing["issue"]]["role"] == "research", "RESEARCH_ONLY")
            need(x.get("sender_stopped") is True, "CONFIRM_PREVIOUS_SENDER_STOPPED")
            self.store.authorize()
            b = self.board
            if self.pending_promotion:
                need(promotion.decision(self,"quarantine")=="quarantine","PROMOTION_ALREADY_VERIFIED")
            b["seq"] += 1
            b["transition"] = secrets.token_hex(16)
            if self.pending_promotion:
                b["basis_review_v1"]["repair_seq"]=b["seq"]
            # Serialize repair attempts across runners before posting the exact body.
            self.store.commit(self.rev, b)
            self.store.post(self.missing["issue"], self.missing["body"])
            return {"repaired": True, "seq": b["seq"], "launch": False, "run": False}
        need(not self.legacy, "MIGRATION_REQUIRED")
        need(not self.missing, "PENDING_COMMENT")
        if cmd=="register-research-inputs":
            return research_evidence.register(self, x)
        if cmd=="register-inspection":
            from .inspection_inputs import register
            return register(self,x)
        if cmd in ("quality-render","quality-ready"):
            need(not self.research_only,"RESEARCH_ONLY")
            return self.quality_action(cmd,x)
        selection = None
        if cmd == "claim-ready":
            need(not self.outbox_status.get("hard_block") and not self.outbox_status.get("posting")
                 and not self.outbox_status.get("completed_unregistered")
                 and not any(f.get("state") == "posting" for e in self.inspections.values()
                             for f in e["findings"]), "OUTBOX_PENDING")
            option, selection = self.select_ready(x)
            if option is None:return self.status({"worker"})
        if self.project.workflow and not self.research_only:
            if cmd=="reconcile-finding":
                from .finding_stream import reconcile
                return reconcile(self, x)
            if cmd=="retry" and x.get("event") in self.inspections:return inspection_flow.retry(self,x["event"],x)
            if x.get("job") in self.active_rows and self.active_rows[x["job"]]["role"]=="inspection":
                return inspection_flow.callback(self,self.active_rows[x["job"]],cmd,x,pinned_route)
            if cmd in ("tick", "claim-ready"):
                if self.outbox_status.get("completed_unregistered"):
                    need(cmd == "tick", "OUTBOX_PENDING")
                    return self.status(allowed_roles)
                pending=inspection_flow.next_event(self)
                # An uncertain external POST always takes precedence; after a
                # verified Issue, admit one available normal role before making
                # the next publication. If no role is available, keep publishing.
                if pending and (self.outbox_status.get("posting") or not eligible or not self.board.get("outbox_prefer_claim")):
                    need(cmd == "tick", "OUTBOX_PENDING")
                    return inspection_flow.publish_next(self,pending)
        if cmd in ("tick", "claim-ready"):
            if not eligible:
                return self.status(allowed_roles)
            o = option if selection else eligible[0]
            route = work_routes.choose(self,o,getattr(self,"_work_policy",None))
            need(route is not None,"WORK_ROUTE_UNAVAILABLE")
            if o["role"]=="inspection":
                # Check the committed tip before consuming the outbox preference.
                if "inputs" in self.inspections[o["event"]]:
                    durable.verify_migration_history(self.store,(self.rev,self.board,self.issues),drained=False)
                maintenance = inspection_flow.supersede(self, o["event"])
                if maintenance:
                    return maintenance
            n = o["issue"]
            proof=None
            old = self.rows.get(n, {})
            if o.get("planning"):
                if old.get("screen_retry_proof") and screen_retry.cached_valid(self,n,old):
                    proof={k:old[k] for k in (*screen_retry.FIELDS,"screen_subject_sha256","screen_retry_proof") if k in old}
                else:proof=screen_retry.recover(self,n,old)
                if proof:
                    sig=direct_worker.screen_signature(self,n,proof)
                    proof["screen_target_signature"]=sig
                    if not direct_worker.canonical_valid(self,dict(old,**proof,source=self.info[n]["source"])):proof=None
                if not proof:
                    # Missing historical screen proof cannot issue a grant or
                    # an unverified planner. Re-screen this exact ticket only.
                    return self.save({"issue":n,"job":old["job"],"state":"discovered","source":self.info[n]["source"],
                                      "reason":"Authentic screen claim/start/finish evidence unavailable."},
                                     "direct_screen_invalid",{"poll":True})
                self.verify_snapshot()
            if self.project.workflow and self.board.get("outbox_prefer_claim"):self.board["outbox_prefer_claim"]=False
            if o["role"]=="inspection":return inspection_flow.claim(self,self.inspections[o["event"]],route)
            r = {} if o["role"] in ("research","screen") or o.get("planning") else old
            if (o["role"] in ("research","screen") or o.get("planning")) and self.project.workflow:
                retry_reason=old.get("reason") if old.get("event")=="retry" else old.get("retry_reason")
                if retry_reason:r["retry_reason"]=retry_reason
            if o["role"] == "research" or o.get("planning"):
                if self.project.workflow:
                    r.update({k:old[k] for k in (*screen_retry.FIELDS,"screen_subject_sha256","screen_retry_proof","screen_target_signature","research_required","planned_by") if k in old})
                prior_plan = old.get("plan") or old.get("prior_plan")
                prior_basis = old.get("basis") if old.get("plan") else old.get("prior_basis")
                if prior_plan:
                    r.update(prior_plan=prior_plan, prior_basis=prior_basis)
            if o["role"]=="research" and self.project.cfg.get(research_intake.FLAG):
                r = {k:v for k,v in r.items() if k in ("prior_plan","prior_basis","retry_reason")}
                r["ticket_study"] = True
                if old.get("match")=="recurrence":
                    r.update(match="recurrence",related=old["related"])
            if hold_retry.FIELD in old:
                r[hold_retry.FIELD]=old[hold_retry.FIELD]
            r.update(work_route=work_routes.binding(route),
                     issue=n, job=secrets.token_hex(16), role=o["role"], state="assigned",
                     thread=None, priority=o["priority"], base=self.basis["commit"],
                     basis=self.basis, source=self.info[n]["source"], released=False)
            if r["role"] == "review":
                need(direct_worker.dependencies_current(self,r), "STALE_DIRECT_WORKER_PLAN")
            if r["role"] == "review" and "release_proof" in r:
                r["released"] = True
                review_reservation.released(self, r)
            a = {"issue": n, "job": r["job"]}
            self.board["active"][r["job"]] = a
            if o.get("planning"):
                r.update(proof)
                need(self.project.cfg.get("direct_worker_v1") and direct_worker.proof_valid(self,r),"SCREEN_REQUIRED")
                r.update(planning=True,scope=[],resources=[])
            elif r["role"] == "worker":
                need(plan_inputs.current(self,r),"STALE_WORKER_INPUTS")
                need(not research_intake.missing(self,r),"WORKER_INPUT_REQUIRED")
                if r.get("planning_basis"):direct_worker.validate_footprint(self,r)
                if self.project.component:
                    self.store.delta().preflight(self.basis)
                    if r.get("dynamic"):
                        need(self.dyn().prepare(self.basis,r["dynamic"]["request"])==r["dynamic"],"DYNAMIC_PLAN_STALE")
                    r["resources"]=self.row_recorded(r)
                    need(not self.conflict(self.row_locks(r)),"RESERVATION_CONFLICT")
                    a["grant"]=secrets.token_hex(16)
                else:
                    a["grant"] = reserve(r, self.project)
            elif r["role"]=="review" and self.project.component and not self.project.whole(r["scope"]):
                self.store.authorize()
                try:
                    r["candidate"]=self.store.stage_component(self.basis,r,r["job"])
                except ValueError as ex:
                    if not str(ex).startswith("REBASE_CONFLICT"):
                        raise
                    r["reason"]=str(ex)
                    return self.end(r,"held","conflict")
                r["integration_job"]=r["job"]
            if r["role"]=="review" and self.project.cfg.get("quality_v1"):
                self.prepare_quality(r)
            if r.get("ticket_study") and r["role"]=="research":
                r["research_inputs"] = research_evidence.capture(self,r,None)
                # A separate read-only assignment consumes this ticket's verified study.
                if o.get("task")=="plan":
                    need(research_evidence.current(self,old,old["study_inputs"]),"STUDY_CHANGED")
                    r.update(study=old["study"],researcher=old["researcher"])
                else:
                    # A ticket's stage is independent of the transport and caller.
                    # An initial study can only record sources/findings or hold.
                    r["study_only"]=True
            elif r["role"] in ("research","screen") or direct_worker.planning(r):
                if self.project.workflow:
                    # Freeze the already-confirmed comparison cohort. Later
                    # arrivals compare against this issue; existing target/
                    # state changes still invalidate the original snapshot.
                    r["comparison_issues"]=sorted(set(self.info)-self.outbox_hidden-{n},key=int)
                comp=self.research(n,r.get("comparison_issues"))[2]
                r["comparison"]=comp["snapshot"]
                if direct_worker.planning(r):r["planning_dependencies"]=direct_worker.dependency_snapshot(self,r)
                if r["role"] == "research" and (n in self.sources or research_evidence.REGISTRY in self.board or research_intake.initial(r) or research_intake.source(r)):
                    r["research_inputs"] = research_evidence.capture(self, r, comp)
                elif r["role"]=="research":
                    guard=research_guard.capture(self,r,comp)
                    if guard:r["research_guard"]=guard
                    r["research_inputs"]=plan_inputs.claim(self,r)
            reply = self.quality_reply(r) | {"work_assignment":route}
            if o.get("planning"):reply["screen_proof_bound"]=True
            if selection:
                r["selection"] = reply["selection"] = selection
            return self.save(r, "claim", reply)
        if cmd == "retry":
            n = str(x["issue"])
            r = self.rows[n]
            need(not self.research_only, "RESEARCH_ONLY")
            quarantine = (self.board["version"] in (3,4)
                          and r["state"] == "review_wait"
                          and self.blocked.get(n) == "changed_after_edit")
            need(
                all(a["issue"] != n for a in self.active.values())
                and type(x["seq"]) is int and x["seq"] == r["seq"]
                and (quarantine or not self.info[n]["blocked"]),
                "NOT_RETRYABLE",
            )
            need(
                (quarantine or r["state"] in {"held", "failed", "reviewed", "duplicate", "ready"}
                 or self.project.workflow and (r["state"]=="screened" or r["state"]=="discovered" and r.get("event")=="retry" and not r.get("screen_actor"))),
                "NOT_RETRYABLE",
            )
            if self.project.workflow:
                need(r["state"]!="duplicate", "DUPLICATE_RETRY_CANONICAL_ONLY")
            proof=None if self.project.cfg.get(research_intake.FLAG) else screen_retry.recover(self,n,r)
            if proof and self.project.cfg.get("direct_worker_v1"):
                proof["screen_target_signature"] = direct_worker.screen_signature(self,n,proof)
                if not direct_worker.canonical_valid(self,dict(proof,issue=n,source=self.info[n]["source"])):
                    proof = None
            retry={"issue":n,"job":r["job"],"state":"screened" if proof else "discovered",
                   "source":self.info[n]["source"],"reason":text(x["reason"])}
            if self.project.cfg.get(research_intake.FLAG):
                if r.get("match")=="recurrence":
                    retry.update(match="recurrence",related=r["related"])
                if r.get("plan") or r.get("prior_plan"):
                    retry.update(prior_plan=r.get("plan") or r["prior_plan"],
                                 prior_basis=r.get("basis") if r.get("plan") else r.get("prior_basis"))
            approved = getattr(self,"_hold_retry",None)
            if approved is not None:
                retry[hold_retry.FIELD]=hold_retry.marker(approved)
            if quarantine:
                from .ledger import quarantine_waiting
                retry.update(quarantine_waiting(self, n, r, x))
            if proof:
                # The prior plan is an aid, not a prepared/approved plan.
                if r.get("plan") or r.get("prior_plan"):
                    retry.update(prior_plan=r.get("plan") or r["prior_plan"],
                                 prior_basis=r.get("basis") if r.get("plan") else r.get("prior_basis"))
                retry.update(proof)
                self.verify_snapshot()
                self.store.verify_input(n,self.issues[n],self.basis,metadata_only=True)
            return self.save(retry,"retry",{"poll":True,"screen_reused":bool(proof)} |
                             ({"quarantined":True,"released":True} if quarantine else {}))
        a = self.active.get(x["job"])
        need(a and a["job"] == x["job"], "STALE_JOB")
        n = a["issue"]
        r = self.rows[n]
        need(r["job"] == a["job"], "INCONSISTENT_JOB")
        need(not self.research_only or r["role"] == "research", "RESEARCH_ONLY")
        if self.project.workflow and cmd not in ("release","fail"):
            # A grantless planner may safely return to screening if the
            # recurrence canonical reopened. Every real edit and other role
            # still requires the authenticated cached proof.
            if not direct_worker.planning(r):
                need(screen_retry.cached_valid(self,n,r),"SCREEN_RETRY_PROOF_INVALID")
                if r.get("planning_basis"):need(direct_worker.proof_valid(self,r),"SCREEN_RETRY_PROOF_INVALID")
        if (cmd not in ("release","fail") and r["state"]=="running"
                and not direct_worker.planning(r)):
            need(direct_worker.dependencies_current(self,r), "STALE_DIRECT_WORKER_PLAN")
        if r["role"]=="review" and cmd in ("start","resume"):
            need(direct_worker.dependencies_current(self,r), "STALE_DIRECT_WORKER_PLAN")
        if cmd=="finish" and hold_retry.FIELD in r:
            study = getattr(self,"_work_study",None)
            if study is None:
                need(getattr(self,"_observed_model",None)==hold_retry.request(r)==hold_retry.MODEL,
                     "ASTRA_TERMINAL_REQUIRED")
            else:
                need(r["role"]=="research" and r.get("study_only") and not r.get("study")
                     and r["job"]==study["job"] and x.get("verdict") in ("studied","hold")
                     and study["study_receipt"]["requested_model"]==hold_retry.request(r)==hold_retry.MODEL,
                     "WORK_STUDY_ONLY")
                r["work_study_v1"]=study["study_receipt"]
        if cmd=="start" and hold_retry.FIELD in r:
            need(getattr(self,"_requested_model",None)==hold_retry.request(r)==hold_retry.MODEL,
                 "ASTRA_HOST_REQUIRED")
        if cmd == "release":
            if r.get("quality_pending"):need(x.get("capture_stopped") is True,"CONFIRM_QUALITY_CAPTURE_STOPPED")
            need(x["seq"] == r["seq"], "STALE_RELEASE")
            r["reason"] = text(x["reason"])
            return self.end(r, "held", "release")
        thread = token(x["thread"]) if cmd != "resume" else None
        if cmd == "fail":
            need(r["state"] == "running" and thread == r["thread"], "WRONG_THREAD")
            if r["role"] == "worker" and not direct_worker.planning(r):
                need(x.get("grant") == a["grant"], "STALE_GRANT")
            elif direct_worker.planning(r):need("grant" not in x,"PLANNING_HAS_NO_GRANT")
            r["reason"] = text(x["reason"])
            return self.end(r, "failed", "fail")
        same_base = r["base"] == self.basis["commit"] and r.get("basis") == self.basis
        if r["role"] in ("research","screen") and not same_base:
            if cmd in ("resume", "start"):
                need(r["state"] == "assigned", "ALREADY_STARTED")
                if cmd == "resume":
                    need(x["seq"] == r["seq"], "STALE_RESUME")
                r["reason"] = "Research must revalidate on the new working basis."
                return self.end(r, "discovered", "stale_research")
            if cmd == "finish":
                need(r["state"] == "running" and thread == r["thread"], "WRONG_THREAD")
                # Preserve bounded research findings as a revalidation aid, never as an approved plan.
                if not r.get("ticket_study"):
                    need(x.get("comparison") == r["comparison"], "RECHECK_DUPLICATES")
                r["reason"] = "Research completed on a superseded working basis; revalidation required."
                if x.get("reference") and x.get("method"):
                    r["plan"] = {"reference": text(x["reference"]), "method": text(x["method"])}
                return self.end(r, "discovered", "stale_research")
        if direct_worker.planning(r) and not same_base and cmd in ("start","resume"):
            need(r["state"]=="assigned","ALREADY_STARTED")
            if cmd=="resume":need(x["seq"]==r["seq"],"STALE_RESUME")
            return direct_worker.stale(self,r,"Planning basis advanced before start.")
        need(same_base or direct_worker.planning(r) or (self.project.component and r["role"]=="worker" and not self.project.whole(r["scope"])), "STALE_BASE")
        d = self.info[n]
        need(not d["blocked"] and d["source"] == r["source"], "INPUT_CHANGED_OR_HELD")
        if cmd in ("resume", "start"):
            need(r["state"] == "assigned", "ALREADY_STARTED")
            # A ready plan can become stale after claim but while awaiting
            # physical worker start. It must not return edit authority.
            if r["role"]=="worker" and r.get("planning_basis") and not direct_worker.ready_valid(self,r):
                return direct_worker.stale(self,r,"Prepared reservation dependencies changed before edit start.")
            if r["role"]=="worker" and not direct_worker.planning(r):
                # An older producer may already have reserved an unstarted edit.
                if not plan_inputs.accepted(self,r) or research_intake.missing(self,r):
                    if cmd=="resume":
                        need(x["seq"]==r["seq"],"STALE_RESUME")
                    r["reason"]="Confirmed acceptance and materials required before editing."
                    return self.end(r,"held","release")
                need(plan_inputs.current(self,r),"STALE_WORKER_INPUTS")
            if direct_worker.planning(r):
                need(self.project.cfg.get("direct_worker_v1"),"DIRECT_WORKER_DISABLED")
                if direct_worker.canonical_valid(self,r):need(direct_worker.proof_valid(self,r),"SCREEN_RETRY_PROOF_INVALID")
                if not direct_worker.start_valid(self,r):
                    return direct_worker.stale(self,r,"Planning related dependencies changed before start.")
            if r["role"] in ("research","screen"):
                if r["role"] == "research" and research_evidence.active(r):
                    valid = research_evidence.valid_start(self, r)
                else:
                    comp=self.research(n,r.get("comparison_issues"))[2]
                    valid,_=research_guard.validate(self,r,comp) if r["role"]=="research" else (comp["snapshot"]==r["comparison"],[])
                if not valid and r.get("ticket_study"):
                    r["reason"]="Required research evidence changed before start."
                    return self.end(r,"discovered","stale_research")
                if not valid:
                    r["reason"] = "Comparison set or related research evidence changed before research started."
                    return self.end(r, "discovered", "stale_comparison")
            if cmd == "resume":
                if r.get("quality_pending"):need(x.get("capture_stopped") is True,"CONFIRM_QUALITY_CAPTURE_STOPPED")
                need(x["seq"] == r["seq"], "STALE_RESUME")
                del self.board["active"][r["job"]]
                r["job"] = a["job"] = secrets.token_hex(16)
                self.board["active"][r["job"]] = a
                if r["role"]=="review" and self.project.cfg.get("quality_v1"):
                    self.prepare_quality(r)
                return self.save(
                    r, "resume", self.quality_reply(r)|{"recovered":True,"work_assignment":pinned_route}
                )
            need(not r.get("quality_pending"),"QUALITY_CAPTURE_PENDING")
            need(
                thread not in ["inspection", r.get("worker"), r.get("researcher"), None if r["role"] == "research" and research_intake.source(r) else r.get("screen_actor"), r.get("planned_by") if r["role"] in ("research","review") else None],
                "INDEPENDENT_THREAD_REQUIRED",
            )
            need(all(other.get("thread") != thread for key, other in self.active_rows.items()
                     if key != r["job"]), "THREAD_BUSY")
            r.update(state="running", thread=thread)
            return self.save(
                r, "start", {"run": True, "grant": a.get("grant"), "job": self.job(r)}
            )
        need(r["state"] == "running" and thread == r["thread"], "WRONG_THREAD")
        if direct_worker.planning(r):
            need("grant" not in x,"PLANNING_HAS_NO_GRANT")
            if direct_worker.canonical_valid(self,r):need(direct_worker.proof_valid(self,r),"SCREEN_RETRY_PROOF_INVALID")
            if cmd=="prepare-worker":return direct_worker.prepare(self,r,a,x)
            if cmd=="finish":return direct_worker.finish(self,r,x)
            need(cmd=="check","PLANNING_READ_ONLY")
        elif r["role"] == "worker":
            need(x.get("grant") == a["grant"], "STALE_GRANT")
        if cmd == "check":
            self.store.verify_input(n, self.issues[n], r["basis"] if self.project.component and r["role"]=="worker" else self.basis, metadata_only=r["role"] in ("research","screen"))
            return {
                "valid": True,
                "run": False,
                "launch": False,
                "scope": r.get("scope", []),
                "allow_edit":r["role"]=="worker" and not direct_worker.planning(r),
                "seq": r["seq"],
            }
        if cmd == "extend":
            need(r["role"] == "worker", "WORKER_REQUIRED")
            if r.get("dynamic"):
                q=dynamic.request(self.project,x["vertex_request"]);old=r["dynamic"]["request"]
                need(q["mesh"]==old["mesh"] and q["type"]==old["type"] and q.get("key")==old.get("key") and q.get("attribute")==old.get("attribute") and q.get("domain")==old.get("domain"),"DYNAMIC_EXTEND_TYPE")
                q=dict(q,indices=sorted(set(q["indices"])|set(old["indices"])),rings=max(q["rings"],old["rings"]))
                p=self.dyn().prepare(r["basis"],q)
                now=self.dyn().prepare(self.basis,q)
                need(all(now.get(k)==p.get(k) for k in ("version","dependency","halo","lock_halo","read_resources")),"REBASE_CONFLICT DYNAMIC_EXTEND")
                draft=dict(r,dynamic=p)
                need(not self.conflict(self.row_locks(draft),ignore=n),"RESERVATION_CONFLICT")
                r.update(dynamic=p,resources=self.row_recorded(draft))
                a["grant"]=secrets.token_hex(16)
            elif self.project.component:
                scope=sorted(set(r["scope"])|set(self.project.scopes_list(x["scope"])))
                self.project.scopes_list(scope)  # no mid-job escalation
                locks=self.project.resources_for(scope)
                need(not self.conflict(locks,ignore=n),"RESERVATION_CONFLICT")
                if r.get("planning_basis"):
                    requested=x.get("operation_types",r["requested_types"])
                    need(type(requested) is list and requested and all(type(t) is str and t in direct_worker.types(self.project) for t in requested)
                         and len(set(requested))==len(requested),"PLANNING_UNSUPPORTED_OPERATION")
                    requested=set(requested)|set(r["requested_types"])
                    supported={self.project.model["resources"][k]["type"] for s in scope for k in self.project.scopes[s]}
                    need(requested<=supported,"PLANNING_OPERATION_NOT_SUPPORTED_IN_SCOPE")
                    r["requested_types"]=sorted(requested)
                r.update(scope=scope,resources=self.project.recorded_resources(scope))
                a["grant"]=secrets.token_hex(16)
            else:
                a["grant"] = reserve(r, self.project, a["grant"], x["scope"])
            return self.save(r, "extend", {"grant": a["grant"], "scope": r["scope"]}|({"job":self.job(r)} if self.project.component else {}))
        need(cmd == "finish", "INVALID_ACTION")
        if r["role"] == "screen":return self.screened(r,x)
        if r["role"] == "research":
            if research_intake.initial(r):
                raise ValueError("LEGACY_ASSIGNMENT_RECONCILE")
            return self.prepared(r, x)
        r["result" if r["role"] == "worker" else "inspection"] = text(x["result"])
        if r["role"] == "worker":
            if self.project.whole(r["scope"]):
                need("patch" not in x and x.get("candidate") and x.get("changed")==r["scope"],
                     "WHOLE_CANDIDATE_REQUIRED")
                self.model.proposed(x["candidate"],self.basis,r["job"])
                if "geometry_v1" in self.project.model:
                    r["candidate_guard"]=self.store.delta().whole_guard(x["candidate"])
            elif self.project.component:
                need(x["base"]==r["basis"]["commit"] and "candidate" not in x and "patch" in x,"TYPED_DELTA_REQUIRED")
                if r.get("planning_basis") and not r.get("dynamic"):
                    ops=x["patch"].get("operations",[])
                    need(type(ops) is list and bool(ops) and all(type(op) is dict and op.get("resource") in self.project.model["resources"]
                        and self.project.model["resources"][op["resource"]]["type"] in r["requested_types"] for op in ops),"OUTSIDE_PLANNED_OPERATION_TYPE")
                self.store.authorize()
                try:
                    h=self.store.store_patch(r["basis"],r["scope"],x["patch"],dynamic_plan=r["dynamic"]) if r.get("dynamic") else self.store.store_patch(r["basis"],r["scope"],x["patch"])
                except ValueError as exc:
                    if not self.project.model.get("geometry_v1") or not (
                        str(exc).startswith("REBASE_CONFLICT") or
                        str(exc) in ("PATCH_BASIS","OLD_VALUE_OR_DEPENDENCY_CHANGED")):
                        raise
                    r["reason"]="PATCH_CONFLICT "+str(exc)
                    return self.end(r,"held","conflict")
                r.update(patch_sha256=h,worker_basis=r["basis"],worker=thread,worker_job=r["job"],
                         evidence=text(x["evidence"]))
                return self.end(r,"review_wait","finish")
            need(
                x["base"] == self.basis["commit"]
                and set(self.project.scopes_list(x["changed"])) <= set(r["scope"]),
                "OUTSIDE_SCOPE_OR_BASE",
            )
            if x.get("candidate") is not None:
                r["candidate"] = self.model.proposed(x["candidate"], self.basis, r["job"])
            r.update(
                evidence=text(x["evidence"]),
                worker=thread,
                changed=x["changed"],
                worker_job=r["job"],
            )
            if self.project.whole(r["scope"]) and any(
                    s["type"]=="material" for s in self.project.model["resources"].values()):
                from .whole_dependency_migration import pre_review
                self.store.verify_candidate(r["candidate"], self.basis)
                proof=pre_review(self.project,self.model,r["candidate"])
                r["whole_preflight"]=proof
                if proof["error"]:
                    r["reason"]="WHOLE_PREFLIGHT "+proof["error"]
                    return self.end(r,"held","finish")
            return self.end(r, "review_wait", "finish")
        need(x["verdict"] in ("pass", "hold", "revise"), "INVALID_VERDICT")
        if x["verdict"] == "pass":
            if review_reservation.released(self, r):
                self.store.load_patch(r["patch_sha256"])
            need(x.get("base") == self.basis["commit"], "STALE_BASE")
            need(
                r.get("candidate") and x.get("candidate") == r["candidate"],
                "NO_MATCHING_CANDIDATE",
            )
            self.model.proposed(r["candidate"], self.basis, r["integration_job"] if self.project.component and not self.project.whole(r["scope"]) else r["worker_job"])
        if x["verdict"]=="pass" and self.project.cfg.get("quality_v1"):
            need(x.get("quality_receipt_sha256")==sha(data(r.get("quality_receipt"))),"QUALITY_RECEIPT_REQUIRED")
        r.update(verdict=x["verdict"], reviewer=thread)
        return self.end(r, "reviewed" if r["verdict"] == "pass" else "held", "finish")

    def screened(self,r,x):
        view,item,comp=self.research(r["issue"],r.get("comparison_issues"))
        need(x["comparison"]==r["comparison"],"RECHECK_DUPLICATES")
        if comp["snapshot"]!=r["comparison"]:
            r["reason"]="comparison changed; screen again"
            return self.end(r,"discovered","stale_comparison")
        target=self.project.ticket(str(x["target"])) if x.get("target") else None
        if target:
            n=str(x["target"])
            need(n in self.info and self.rows.get(n,{}).get("state")!="duplicate","INVALID_TARGET")
        screening.route(view,item,x["verdict"],target,x["reason"],"screen",r["thread"])
        r.update(screen_actor=r["thread"],screen_source=r["source"],screening=item["comparison"],
                 match=item["match"],related=item["related"],
                 screen_subject_sha256=screen_retry.subject_hash(self.issues[r["issue"]],self.project))
        if self.project.cfg.get("direct_worker_v1") and target and r["match"]=="recurrence":
            r["screen_target_signature"]=direct_worker.canonical_signature(self,str(x["target"]))
        state="duplicate" if r["match"]=="duplicate" else "held" if r["match"]=="suspected_duplicate" else "screened"
        return self.end(r,state,"finish")

    def prepared(self, r, x):
        study = r.get("ticket_study")
        if study:
            need(research_evidence.active(r) and x.get("verdict") in ("ready","hold","studied") and
                 not {"decision","comparison","target"}.intersection(x), "TICKET_STUDY_RESULT")
            if r.get("study_only"):
                need(x["verdict"] in ("studied","hold"),"STUDY_ONLY")
            elif r.get("study"):
                need(x["verdict"] in ("ready","hold"),"PLAN_ONLY")
            item = description(r["issue"],self.info[r["issue"]],self.project)
            item.update(priority=r["priority"],queued=1,inspector="inspection")
        else:
            view, item, comp = self.research(r["issue"],r.get("comparison_issues"))
            need(x["comparison"] == r["comparison"], "RECHECK_DUPLICATES")
        structured = research_evidence.active(r)
        if structured:
            need(set(x) <= {"job", "thread", "comparison", "verdict", "reason", "reference",
                            "method", "scope", "operation_types", "vertex_request", "target", "acceptance",
                            research_evidence.FIELD},
                 "RESEARCH_MIXED_CONTRACT")
            if x["verdict"] == "hold":
                r.update(researcher=r["thread"], reason=text(x["reason"]))
                return self.end(r, "held", "finish")
            if study and x["verdict"]=="studied":
                need("study" not in r and set(x)=={"job","thread","verdict","reason","reference",research_evidence.FIELD},
                     "STUDY_FIELDS")
                proof = research_evidence.prepare(self,r,x)
                if not proof:
                    r["reason"]="Required research evidence changed."
                    return self.end(r,"discovered","stale_research")
                r.update(study=dict(reference=text(x["reference"]),findings=text(x["reason"])),
                         researcher=r["thread"],study_inputs=proof,
                         research_validation={research_evidence.FIELD:deepcopy(x[research_evidence.FIELD])})
                return self.end(r,"discovered","finish")
            info = self.info[r["issue"]]
            condition = ticket_links.acceptance(info,x)
            if (study or "ticket" in info or "acceptance" in x) and not condition:
                r.update(researcher=r["thread"],reason="Define the target, measurement and acceptance criterion.")
                return self.end(r,"held","finish")
            proof = research_evidence.prepare(self, r, x)
            valid = declared = bool(proof)
            relaxed = scoped = False
            if proof:
                r["research_validation" if study else "research_comparison_validation"] = {research_evidence.FIELD: deepcopy(x[research_evidence.FIELD])}
        else:
            need(research_evidence.FIELD not in x, "RESEARCH_MIXED_CONTRACT")
            scoped=research_guard.scoped(x)
            relaxed=scoped or comp["snapshot"]!=r["comparison"]
            proof=None
            if scoped:
                # The material proof is the one carried through worker and review.
                # Intake only strips whitespace from the two submitted plan fields.
                proposed={k:x.get(k,"") for k in ("reference","method")}
                proof=plan_inputs.prepare(self,dict(r,plan=proposed),x,comp=comp)
            valid,changes=research_guard.validate(self,r,comp,proof=proof)
            declared=bool(proof) if scoped else not relaxed or research_guard.attested(self,r,x)
        if study and not valid:
            r["reason"]="Required research evidence changed."
            return self.end(r,"discovered","stale_research")
        if not valid or not declared:
            r["reason"] = "Comparison set or related research evidence changed; revalidation required."
            return self.end(r, "discovered", "stale_comparison")
        if relaxed:
            # A second complete authenticated observation protects the
            # relaxed path against out-of-band Issue edits during validation.
            # The normal state-ref CAS still protects concurrent durable writers.
            self.verify_snapshot()
            contract=research_guard.contract(r)
            r["research_comparison_validation"]={"original":r["comparison"],"current":comp["snapshot"],
                "dependency_sha256":contract["sha256"],"unrelated_duplicates":changes,
                "consulted_issues":sorted(x["research_dependency_attestation"]["consulted_issues"],key=int)}
            if scoped:
                r["research_comparison_validation"]["title_only_issues"]=sorted(
                    x["research_dependency_attestation"]["title_only_issues"],key=int)
        if x["verdict"] == "hold":
            r.update(researcher=r["thread"], reason=text(x["reason"]))
            return self.end(r, "held", "finish")
        if study:
            if r.get("study"):
                r["planned_by"]=r["thread"]
            else:
                r["researcher"]=r["thread"]
        elif self.project.workflow:
            need(r.get("screen_actor") and r.get("screen_source")==r["source"] and r.get("match") in ("new","recurrence"),"SCREEN_REQUIRED")
            need(x["verdict"]=="different" and not x.get("target"),"RESEARCH_MUST_NOT_SCREEN")
            item.update(state="research_wait",comparison=r["screening"],match=r["match"],related=r["related"])
            r["researcher"]=r["thread"]
        else:
            target = self.project.ticket(str(x["target"])) if x.get("target") else None
            if target:
                need(
                    str(x["target"]) in self.info
                    and self.rows.get(str(x["target"]), {}).get("state") != "duplicate",
                    "INVALID_TARGET",
                )
            screening.route(
                view, item, x["verdict"], target, x["reason"], "research", r["thread"]
            )
            r.update(
                researcher=r["thread"],
                screening=item["comparison"],
                match=item["match"],
                related=item["related"],
            )
            if r["match"] in ("duplicate", "suspected_duplicate"):
                return self.end(
                    r, "duplicate" if r["match"] == "duplicate" else "held", "finish"
                )
        if x.get("scope")==[dynamic.SCOPE]:
            try:
                q=dynamic.request(self.project,x["vertex_request"])
                need(x.get("operation_types")==[q["type"]],"DYNAMIC_OPERATION_TYPE")
                p=self.dyn().prepare(self.basis,q)
            except (ValueError,KeyError) as ex:
                r.update(reason="dynamic_scope_hold: "+str(ex)[:300],plan={"reference":text(x["reference"]),"method":text(x["method"])})
                return self.end(r,"held","finish")
            r.update(dynamic=p,requested_types=[q["type"]])
        elif self.project.whole(x.get("scope")):
            need(x.get("operation_types")==["whole_blend"], "EXPLICIT_WHOLE_REQUIRED")
            r["requested_types"]=["whole_blend"]
        elif self.project.component:
            requested=x.get("operation_types",[])
            allowed={s["type"] for s in self.project.model["resources"].values()}
            if type(requested)!=list or not requested or not all(type(t)==str and t in allowed for t in requested):
                r.update(reason="unsupported_operation_type: no parallel assignment; explicit separate whole-blend approval required",
                         requested_types=requested if isinstance(requested,list) and all(isinstance(t,str) for t in requested) else [],
                         plan={"reference":text(x["reference"]),"method":text(x["method"])})
                return self.end(r,"held","finish")
            try:
                scope=self.project.scopes_list(x["scope"])
            except ValueError:
                r.update(reason="unsupported_scope: no parallel assignment; configure tested adapter",requested_types=requested,
                         plan={"reference":text(x["reference"]),"method":text(x["method"])})
                return self.end(r,"held","finish")
            supported={self.project.model["resources"][k]["type"] for s in scope for k in self.project.scopes[s]}
            if not set(requested)<=supported:
                r.update(reason="operation_not_supported_in_scope",requested_types=requested,
                         plan={"reference":text(x["reference"]),"method":text(x["method"])})
                return self.end(r,"held","finish")
            r["requested_types"]=sorted(set(requested))
        # No slot until the research record is durable on the issue.
        graph = graph_for(item, self.basis["commit"])
        cfg = self.cfg | {"workers": []}
        controller.operate(None, cfg, graph, "inbox", r["thread"], item["id"], {})
        controller.operate(
            None,
            cfg,
            graph,
            "ready",
            r["thread"],
            item["id"],
            {"reference": x["reference"], "method": x["method"]},
        )
        need(item["state"] == "ready", "NOT_READY")
        r.update(
            plan={"reference": item["research_reference"], "method": item["method"]},
            scope=[dynamic.SCOPE] if r.get("dynamic") else self.project.scopes_list(x["scope"]),
        )
        if structured and condition:
            r["plan"]["acceptance"] = condition
        if scoped:
            need(r["plan"]=={k:text(v) for k,v in proposed.items()},"RESEARCH_PLAN_CHANGED")
        elif not structured:
            proof=plan_inputs.prepare(self,r,x,comp=comp)
        if not proof:
            r["reason"]="Research inputs changed or missing. Revalidate the plan."
            return self.end(r,"discovered","stale_comparison")
        r["plan_inputs"]=proof
        return self.end(r, "ready", "finish")



class PostCommitUnknown(ValueError):
    def __init__(self,result):
        super().__init__(result["error"]);self.result=result


def verify_issue_readback(before,after,old_heads,board,owner):
    """Exactly one expected owner receipt addition, or no Issue change.

    This also covers non-machine owner constraint notes, source text and
    comparison inputs that are mutable outside the Git state CAS.
    """
    need(set(before)==set(after),"POST_CAS_ISSUE_SET_CHANGED")
    new_heads=board["heads"]
    changed=[n for n in set(old_heads)|set(new_heads) if old_heads.get(n)!=new_heads.get(n)]
    need(len(changed)<=1 and set(old_heads)<=set(new_heads),"POST_CAS_HEAD_CHANGE")
    target=changed[0] if changed else None
    pending=board.get("pending")
    if target is not None:
        need(pending and pending["issue"]==target and sha(pending["body"].encode())==new_heads[target],
             "POST_CAS_EXPECTED_RECEIPT")
    for n,original in before.items():
        actual=after[n]
        oldnotes={c["id"]:c for c in original["notes"]}
        notes={c["id"]:c for c in actual["notes"]}
        need(len(oldnotes)==len(original["notes"]) and len(notes)==len(actual["notes"])
             and all(notes.get(k)==v for k,v in oldnotes.items()),"POST_CAS_OLD_NOTE_CHANGED")
        added=set(notes)-set(oldnotes)
        if n==target:
            need(len(added)==1 and actual["comments"]==original["comments"]+1,"POST_CAS_EXPECTED_RECEIPT")
            c=notes[next(iter(added))]
            need(c.get("user",{}).get("login")==owner and c["body"]==pending["body"]
                 and ("issue_url" not in c or c["issue_url"].endswith("/"+n)),"POST_CAS_EXPECTED_RECEIPT")
            ignore={"notes","comments","updated_at"}
        else:
            need(not added and actual["comments"]==original["comments"],"POST_CAS_ISSUE_NOTES_CHANGED")
            ignore={"notes"}
        need(data({k:v for k,v in original.items() if k not in ignore})==
             data({k:v for k,v in actual.items() if k not in ignore}),"POST_CAS_ISSUE_SOURCE_CHANGED")


def verify_launch_pointers(queue,post,action,payload,out,prior):
    """Revalidate exact launch/continuation inputs after the committed CAS.

    Ordinary queue start already checks its input before committing. This
    second check catches branch/file modification in the confirmation window.
    Recovery/fail operations must remain possible even if that input is lost.
    """
    op=payload.get("operation") if action=="durable-callback" else action
    if out.get("run") is True or (op=="extend" and out.get("grant")) or (op=="prepare-worker" and out.get("edit_ready")):
        job_id=payload.get("job") or out.get("job_id")
        r=post.active_rows.get(job_id)
        need(r and r["state"]=="running" and prior and prior["role"]==r["role"],
             "POST_CAS_LAUNCH_ROW")
        if op=="prepare-worker":
            need(direct_worker.planning(prior) and not direct_worker.planning(r) and r["thread"]==prior["thread"]
                 and out.get("grant")==post.active[job_id].get("grant") and out["job"]["allow_edit"] is True,
                 "POST_CAS_PLANNING_GRANT")
        pointer=r["basis"];role=r["role"];meta=role in ("research","screen")
        post.model.verify_source(post.store.api,pointer,metadata_only=meta)
        if post.basis!=pointer:
            post.model.verify_source(post.store.api,post.basis,metadata_only=True)
        if role=="review":
            post.model.verify_source(post.store.api,r["candidate"],queue.basis,metadata_only=False)
    elif out.get("migrated") is True:
        post.model.verify_source(post.store.api, post.basis)
    elif out.get("advanced") is True:
        # Independent promotion is also an acceptance of an immutable
        # candidate, not permission to promote a pointer moved mid-CAS.
        post.model.verify_source(post.store.api,queue.basis,metadata_only=True)
        post.model.verify_source(post.store.api,post.basis,queue.basis,metadata_only=False)


def verified_handle(queue,action,payload,*,confirm_claim=False,readback=None):
    """Actual CLI/session only: never return a launch after stale readback.

    The pure connector planner uses Queue.handle directly; its authenticated
    bridge independently validates the new state and all owner receipts.
    """
    old_rev=queue.rev;old_seq=queue.board["seq"];store=queue.store
    old_issues=deepcopy(queue.issues);old_heads=deepcopy(queue.board["heads"])
    prior=deepcopy(queue.active_rows.get(payload.get("job")))
    from . import same_ref
    same_ref.current(queue.project,queue.rev,queue.board,queue.issues)
    ledger_mode = queue.board["version"] == 4
    if ledger_mode:
        durable.verify_migration_history(store, (queue.rev, queue.board, queue.issues), drained=False)
        if action in ("tick", "claim-ready"):
            confirm_claim = True
    if confirm_claim:
        need(action in ("tick","claim-ready"),"COMPLETION_CLAIM_ACTION")
        if queue.rev and not ledger_mode:durable.verify_migration_history(store,(queue.rev,queue.board,queue.issues),drained=False)
    queue._host_review=isinstance(store,GitHub) and queue.board["version"]==3
    out=queue.handle(action,payload)
    # A combined approval or its compensating CAS writes a different
    # identity on the same authenticated ref. Reopen with that exact config.
    store=getattr(queue,"_publication_store",store)
    if action in ("report-finding","reconcile-finding") or (action=="durable-callback" and payload.get("operation")=="report-finding"):
        # Stream writes authenticate their own two CAS edges around Issue POST.
        return out
    lifecycle={"register-research-inputs","register-inspection","migrate-ledger","reconcile-promotion","start","finish","extend","prepare-worker","fail","release","resume","retry","durable-start",
               "durable-observe","durable-callback","migrate","rollback"}
    retry_claimed=(action in ("tick","claim-ready") and bool(out.get("launch") or out.get("quality_pending"))
                   and (queue.rows.get(out.get("issue"),{}).get("screen_retry_proof") is not None or out.get("screen_proof_bound") is True))
    input_claimed=(action=="tick" and out.get("launch") and isinstance(out.get("job"),dict)
                   and ((out["job"].get("role")=="inspection" and "inputs" in out["job"])
                        or "research_contract" in out["job"]))
    claimed=input_claimed or retry_claimed or (confirm_claim and action in ("tick","claim-ready") and bool(out.get("launch") or out.get("quality_pending")))
    if (not ledger_mode and action not in lifecycle and not claimed) or queue.board["seq"]==old_seq:return out
    pre_stats=getattr(store,"_proof_stats",None)
    pre_anchor=getattr(store,"_proof_candidate",None)
    pre_cache=getattr(store,"_proof_cache",None)
    from .history_cache import Anchor,ProofCache
    post_rev=None
    try:
        post=Queue(store,research_only=queue.research_only);post_rev=post.rev
        if action=="register-research-inputs":
            research_evidence.registered(post, payload, queue._published_rev)
        if action=="register-inspection":
            from .inspection_inputs import verify_files
            need(post.rev==queue._published_rev,"INSPECTION_INPUT_REF")
            post.model.verify_source(post.store.api,post.basis)
            verify_files(post,post.inspections[out["event"]])
        if hasattr(queue,"_publication_store"):
            need(post.rev==queue._published_rev,"PROMOTION_COMMIT_MISMATCH")
        need(post.rev is not None and post.rev!=old_rev and data(post.board)==data(queue.board)
             and not post.missing,"DURABLE_POST_CAS_READBACK")
        if ledger_mode:
            from .ledger import verify_inputs
            verify_inputs(queue, post, prior, out, old_issues)
        else:
            verify_issue_readback(old_issues,post.issues,old_heads,post.board,queue.project.owner)
            plan_inputs.verify_written(post,out)
        if (action=="retry" and out.get("screen_reused") is True) or retry_claimed:
            n=out.get("issue");r=post.rows.get(n,{})
            need(r.get("screen_retry_proof") is not None and screen_retry.cached_valid(post,n,r),
                 "SCREEN_RETRY_POST_CAS_PROOF")
        # The old-tip proof was already completed in this trusted process;
        # use it temporarily and recheck all historical owner receipts.
        if type(pre_cache) is ProofCache and type(pre_anchor) is Anchor:
            temp=ProofCache();temp.anchor=pre_anchor;store._proof_cache=temp
        durable.verify_migration_history(store,(post.rev,post.board,post.issues),
                                        drained=False,expected_parent=old_rev)
        verify_launch_pointers(queue,post,action,payload,out,prior)
        if ((out.get("launch") or out.get("run")) and isinstance(out.get("job"),dict)
                and out["job"].get("role")=="inspection"):
            from .inspection_inputs import verify_files
            verify_files(post,post.inspections[out["job"]["event"]])
        if claimed:
            row=post.active_rows.get(out.get("job_id"))
            need(row and row["state"]=="assigned" and row["seq"]==out.get("seq"),"COMPLETION_CLAIM_READBACK")
            post.model.verify_source(post.store.api,row["basis"],metadata_only=row["role"] in ("research","screen"))
            if row["role"]=="review":post.model.verify_source(post.store.api,row["candidate"],post.basis,metadata_only=False)
        post_stats=getattr(store,"_proof_stats",None)
        if pre_stats and post_stats:
            store._proof_stats=dict(pre_stats,post_mode=post_stats["mode"],
                 post_visited=post_stats["visited"],post_history_reads=post_stats["history_reads"],
                 total_history_reads=pre_stats["history_reads"]+post_stats["history_reads"])
        if (ledger_mode or queue._host_review) and out.get("advanced"):
            promotion.verify_artifact(post,old_rev)
            # History replay and quality reads may take time. Re-read the
            # exact tip and live linked inputs immediately before sealing.
            fresh = Queue(store,research_only=queue.research_only)
            need(fresh.rev == post.rev and data(fresh.board) == data(post.board),
                 "PROMOTION_REF_CHANGED")
            if ledger_mode:
                verify_inputs(queue,fresh,prior,out,old_issues)
            else:
                verify_issue_readback(old_issues,fresh.issues,old_heads,fresh.board,queue.project.owner)
                plan_inputs.verify_written(fresh,out)
            if hasattr(queue,"_whole_dependency"):
                from .whole_dependency_migration import verify_transition
                verify_transition(queue,fresh,out)
            promotion.confirm(fresh,old_rev)
        if out.get("reconciled") and action=="reconcile-promotion":
            post.model.verify_source(post.store.api,post.basis)
            need(not post.pending_promotion and post.basis==out["basis"],"PROMOTION_RECOVERY_READBACK")
        store._post_verified=True
        if readback is not None and not post.pending_promotion and not out.get("advanced"):
            readback.append(post)
        return out
    except (ValueError,TypeError,KeyError,IndexError,OSError,AttributeError,RuntimeError,subprocess.TimeoutExpired) as e:
        # The CAS may already be committed. Do not retry or allow the caller to
        # act on a stale launch/grant/result. Explicit reconciliation is required.
        raise PostCommitUnknown({"error":"POST_CAS_UNCERTAIN: "+str(e),"confirmed":False,
              "unknown":True,"reconcile":True,"launch":False,"run":False,
              "seq":out.get("seq"),"job_id":out.get("job_id"),"commit":post_rev}) from e

def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("action", choices=ACTIONS)
    p.add_argument(
        "--live", action="store_true", help="allow configured private project state ref and Issue comments"
    )
    p.add_argument("--config", type=str, default=str(DEFAULT_PATH),
                   help="trusted project configuration file")
    p.add_argument("--research-only", action="store_true",
                   help="metadata-only research runner; no editing or approval commands")
    p.add_argument("--allow-role", action="append", metavar="ROLE",
                   help="temporary queue/tick admission allowlist; repeat for inspection, screen, research (never worker/review)")
    p.add_argument("--local-host", action="store_true",
                   help="restrict admission to explicitly configured local role actors")
    a = p.parse_args()
    need(not a.local_host or a.action in ("queue","tick","start","resume","quality-render","quality-ready"),
         "LOCAL_HOST_ACTION")
    need(a.allow_role is None or a.action in ("queue", "tick"), "ROLE_FILTER_ACTION")
    if a.action == "capabilities":
        return describe(load(a.config))
    readonly = a.action in ("queue", "check", "durable-status")
    need(readonly or a.live or a.action in ("repair-created","migrate-ledger"), "USE_QUEUE_FOR_READ_ONLY")
    x = (
        {}
        if a.action in ("queue", "tick", "durable-status")
        else json.load(sys.stdin, object_pairs_hook=unique)
    )
    need(type(x) == dict, "OBJECT_REQUIRED")
    if a.allow_role is not None: x = {"allowed_roles": a.allow_role}
    ingress = durable.terminal_ingress(x) if a.action=="durable-observe" and x.get("state")=="terminal" else None
    queue = Queue(GitHub(a.live and not readonly, load(a.config)),
                  research_only=a.research_only,local_host=a.local_host)
    queue._terminal_ingress = ingress
    return verified_handle(queue,a.action,x)


if __name__ == "__main__":
    try:
        print(data(main()).decode())
    except PostCommitUnknown as exc:
        print(data(exc.result).decode());sys.exit(2)
    except (
        ValueError,
        TypeError,
        KeyError,
        IndexError,
        OSError,
        AttributeError,
        subprocess.TimeoutExpired,
    ) as exc:
        print(data({"error": str(exc), "launch": False, "run": False}).decode())
        sys.exit(2)

