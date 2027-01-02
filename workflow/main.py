"""Run serial Issues from a registered local Work using the trusted launch selection."""
import argparse
import fcntl
from pathlib import Path
import os
import re
import sys
import tempfile

from . import artifacts, ticket_links
from studio.api import data, digest as file_digest, jsonfile, need, sha
from .transition import IssueAuthority, MARK, NOTE, last, state, subject
from . import direct, inspection, reconsider
from .policy import policy, allowed, MODEL
from .issue import GitHub
from .project import load


def verify_pass(answer):
    need(answer.get("verdict") == "pass" and all(answer.get(k) is True for k in
         ("local", "surroundings", "overall", "instructions", "within_scope"))
         and isinstance(answer.get("result"), str) and answer["result"].strip(), "REVIEW_RESULT")


def retry_edit(records):
    for record in reversed(records):
        if record["kind"] == "reconsider":
            return False
        if record["kind"] == "work" and record["result"]["role"] == "review":
            return record["result"]["result"].get("verdict") == "revise"
        if record["kind"] == "legacy" and ("astra_retry_v1" in record["event"]["job"]
                                             or record["event"].get("attempt", {}).get("state") == "held"):
            return True
    return False


def previous(records, role):
    for record in reversed(records):
        if record["kind"] == "work" and record["result"]["role"] == role:
            return record["result"]["result"]
        if record["kind"] == "legacy":
            event = record["event"]
            job = event["job"]
            if role == "research" and job.get("study"):
                return job["study"]
            if role == "research" and job.get("plan", {}).get("reference"):
                return dict(reference=job["plan"]["reference"])
            if role == "plan" and job.get("plan"):
                plan = dict(job["plan"])
                reservation = event["reservation"]
                if "scope" in reservation:
                    plan["scope"] = reservation["scope"]
                if job.get("requested_types"):
                    plan["operation_types"] = job["requested_types"]
                if reservation.get("dynamic"):
                    old = reservation["dynamic"]
                    plan.update(vertex_request=old["request"],
                                geometry=sha(data({k:v for k,v in old.items() if k != "basis"})))
                return plan
    raise ValueError("PRIOR_WORK_REQUIRED")


def incompatibility(exc):
    message = str(exc)
    for reason in ("CONSULT_OWNER", "INSPECTION_BASIS_CHANGED", "DYNAMIC_TOPOLOGY", "DYNAMIC_INDEX_RANGE", "DYNAMIC_HAIR_DEPENDENCY",
                   "DYNAMIC_MESH_USERS", "DYNAMIC_PLAN_STALE", "REBASE_CONFLICT",
                   "OLD_VALUE_OR_DEPENDENCY_CHANGED", "MESH_REQUIRED", "SHAPE_KEY_REQUIRED",
                   "BLOCK_TEXT_CHANGED", "WHOLE_PREFLIGHT", "FILE_REQUIRED", "EXPLICIT_ARTIFACT_REQUIRED",
                   "ISSUE_CONTENT_CHANGED", "ACCEPTANCE_REQUIRED", "PRIOR_WORK_REQUIRED"):
        if message.startswith(reason) or (message.startswith(("DYNAMIC_FAILED ", "BLENDER_DELTA_FAILED "))
                                         and "ValueError: " + reason in message):
            return reason


class Workflow:
    def __init__(self, client, args):
        self.client, self.args = client, args
        self.actor, self.resume = args.actor, args.resume
        self.role = "inspection" if args.stage == "issue" else args.stage
        self.held_snapshot = None
        self.path = client.model.root / "project_current.json"
        self.rules = policy(client)
        need(self.rules["actors"].get(self.actor) == self.role, "LOCAL_ROLE_REQUIRED")
        need(os.path.isabs(args.workspace) and os.path.isdir(args.workspace)
             and args.reserve_bytes >= 0, "DIRECT_WORKSPACE")
        self.auth = IssueAuthority(client, client.project.owner, serial_writer=True,
                                   worker_roles=self.rules["actors"], publish=self.publish)

    def check(self):
        project = load(self.args.config)
        rules = project.rules if project.launch is not None else policy(self.client)
        need(project.cfg == self.client.project.cfg and project.launch == self.client.project.launch
             and rules == self.rules,
             "REGISTRATION_CHANGED")
        self.client.authorize()

    def current(self):
        value = jsonfile(self.path)
        need(value["project"] == self.client.project.identity, "PROJECT_CHANGED")
        if "protected" in value:
            self.client.model.protected = value["protected"]
        return value

    def publish(self, n, claim, records, result):
        proof = previous(records, "edit")
        base, candidate = proof["basis"], proof["candidate"]
        receipt = artifacts.verify(self.client, proof)
        need(proof["worker"] != claim["result"]["actor"] and
             result["quality_sha256"] == receipt, "REVIEW_BINDING")
        key = claim["operation"]
        verify_pass(result)
        need(proof["policy"] == sha(data(self.rules)), "SCOPE_CHANGED")
        allowed(self.rules, previous(records, "plan"))
        current = self.current()
        need(current["basis"] in (base, candidate), "STALE_BASE")
        row, notes, _ = self.auth.target(n)
        need(subject(row, notes) == claim["result"]["subject"] and state(row)[0] == "review-running",
             "ISSUE_CONTENT_CHANGED")
        need(artifacts.materials(self.client, row, [c["body"] for c in notes
             if not c["body"].startswith((MARK, NOTE)) and c["user"]["login"] == self.client.project.owner])
             == proof["materials"], "ISSUE_CONTENT_CHANGED")
        artifacts.verify(self.client, proof)
        updated = dict(project=current["project"], basis=candidate)
        if "guard" in proof or "protected" in current:
            updated["protected"] = proof.get("guard", current.get("protected"))
        if current["basis"] == base:
            with tempfile.NamedTemporaryFile(dir=self.path.parent, delete=False) as tmp:
                tmp.write(data(updated))
                tmp.flush()
                os.fsync(tmp.fileno())
            need(self.current() == current, "STALE_BASE")
            os.replace(tmp.name, self.path)
        need(self.current() == updated, "BASIS_UNCONFIRMED")
        self.auth.record(n, "adopted", key+"/adopt", dict(basis=base, candidate=candidate))

    def packet(self, selected, claim, base):
        issue, notes, records = (selected[k] for k in ("issue","comments","records"))
        role = selected["role"]
        if role == "inspection":
            inspection.validate(issue, base)
        version = subject(issue, notes)
        need(version == claim["result"]["subject"], "ISSUE_CONTENT_CHANGED")
        corrections = [c["body"] for c in notes if not c["body"].startswith((MARK, NOTE))
                       and c["user"]["login"] == self.client.project.owner]
        material = artifacts.materials(self.client, issue, corrections)
        packet = dict(job=claim["operation"].split(":")[1], role=role, issue=issue["number"],
                      title=issue["title"], body=issue["body"], corrections=corrections,
                      prompt=direct.prompt(role),
                      instructions=self.rules["instructions"], policy=sha(data(self.rules)), basis=base, materials=material,
                      sources=[r["value"] for r in records if r["kind"] == "sources"])
        if role == "plan":
            packet["allowed_scopes"] = self.rules["scopes"]
            packet["allowed_types"] = self.rules["operation_types"]
        if role == "inspection":
            packet["inspection"] = self.client.project.workflow
        if role in ("plan","edit","review"):
            work = last(records, "work")
            if work:
                need(work["result"].get("subject", version) == version and
                     work["result"]["result"].get("materials", material) == material, "ISSUE_CONTENT_CHANGED")
            packet["study"] = previous(records,"research")
        if role in ("edit","review"):
            plan = previous(records, "plan")
            need(plan.get("operation_types") and plan.get("scope") and plan.get("method"), "PRIOR_WORK_REQUIRED")
            need(ticket_links.acceptance({"ticket":material}, plan), "ACCEPTANCE_REQUIRED")
            packet["plan"] = plan
        self.client.model.verify_source(self.client.api, base)
        if role == "edit":
            need(self.client.project.workflow and self.client.project.cfg.get("quality_v1"), "QUALITY_CONFIG_REQUIRED")
            allowed(self.rules, plan)
            if self.client.project.component:
                self.client.delta().preflight(base)
            dynamic, _ = artifacts.footprint(self.client, base, plan)
            if dynamic:
                packet["dynamic"] = dynamic
            if retry_edit(records) or str(issue["number"]) in self.rules.get("astra_only", []):
                prior = last(records, "work")
                if prior and prior["result"]["role"] == "review":
                    packet["feedback"] = prior["result"]["result"]
                packet["model"] = MODEL
        if role == "review":
            proof = previous(records, "edit")
            need(proof.get("policy") == packet["policy"], "CONSULT_OWNER")
            need(proof["basis"] == base and proof["worker"] != claim["result"]["actor"], "REVIEW_BINDING")
            packet.update(artifact=proof, quality_sha256=artifacts.verify(self.client, proof))
        return packet

    def integrate(self, key, answer_digest, base, row, job):
        # Publish evidence on the selected Issue before the uncertain ref POST.
        n = key.split(":")[0]
        records = self.auth.target(n)[2]
        intent = dict(basis=base, patch=row["patch_sha256"], answer=answer_digest)
        stage = key + "/stage"
        prior = next((r for r in records if r.get("operation") == stage), None)
        if prior:
            need(prior["result"] == intent, "CANDIDATE_INPUT_CHANGED")
            saved = next((r for r in records if r.get("operation") == stage+"/pointer"), None)
            need(saved, "CANDIDATE_UNCONFIRMED")
            pointer = self.client.model.proposed(saved["result"], base, job)
            self.client.verify_candidate(pointer, base)
            return pointer
        self.auth.record(n, "intent", stage, intent, records=records)
        def pin(pointer):
            self.auth.record(n, "created", stage+"/pointer", pointer)
        return self.client.stage_component(base, row, job, before_ref=pin)

    def accept(self, actor, packet, key, answer):
        role = packet["role"]
        need(type(answer) is dict, "ISSUE_RESULT")
        verdict = answer.get("verdict")
        if verdict in ("hold", "revise"):
            need(verdict == "hold" or role == "review", "REVIEW_ONLY")
            need(role != "edit" or answer.get("editing_stopped") is True, "EDIT_STOP_REQUIRED")
            reason = answer.get("reason") or answer.get("result")
            need(isinstance(reason, str) and reason.strip(), "ISSUE_HOLD_REASON")
            return dict(verdict=verdict, reason=reason)
        for link, expected in packet["materials"]["files"].items():
            path = ticket_links.local_path(link)
            need(file_digest(ticket_links.file(self.client, path)) == expected, "ISSUE_CONTENT_CHANGED")
        if role == "research":
            need(verdict == "studied" and set(answer) == {"verdict","reference","reason"}, "STUDY_FIELDS")
            need(answer.get("reference") and answer.get("reason"), "STUDY_REQUIRED")
        elif role == "plan":
            need(verdict == "ready" and set(answer) <= {"verdict","method","reference","reason","acceptance",
                 "operation_types","scope","vertex_request"}, "PLAN_FIELDS")
            need(answer.get("method") and ticket_links.acceptance({"ticket":packet["materials"]}, answer),
                 "ACCEPTANCE_REQUIRED")
            answer = dict(answer, acceptance=ticket_links.acceptance({"ticket":packet["materials"]}, answer))
            allowed(self.rules, answer)
            _, fingerprint = artifacts.footprint(self.client, packet["basis"], answer)
            if fingerprint:
                answer["geometry"] = fingerprint
        elif role == "edit":
            need(set(answer) <= {"result","evidence","patch","candidate","changed"}, "EDIT_FIELDS")
            def integrate(base, row, job):
                return self.integrate(key, sha(data(answer)), base, row, job)
            return dict(artifacts.stage(self.client, packet, answer, integrate=integrate),
                        worker=actor, policy=packet["policy"], verdict="submitted",
                        materials=packet["materials"])
        elif role == "review":
            need(verdict == "pass" and type(answer.get("within_scope")) is bool, "REVIEW_RESULT")
            if not answer["within_scope"]:
                return dict(verdict="hold", reason="CONSULT_OWNER")
            checks = {"local", "surroundings", "overall", "instructions"}
            need(set(answer) == checks | {"verdict", "within_scope", "result"}, "REVIEW_RESULT")
            verify_pass(answer)
            answer = dict(answer, quality_sha256=packet["quality_sha256"])
        elif role == "inspection":
            answer = inspection.accept(packet, answer, self.client.project.workflow["max_findings"])
        return dict(answer, materials=packet["materials"])

    def exchange(self, key, selected):
        n = key.split(":")[0]
        records = selected["records"]
        sent = next((r["result"] for r in records if r.get("operation") == key+"/direct"), None)
        resume = sent is not None
        claim = last(records, "claim")
        try:
            packet = self.packet(selected, claim, self.current()["basis"])
        except ValueError as exc:
            reason = incompatibility(exc)
            if not reason:
                raise
            if not resume:
                return dict(verdict="hold", reason=reason)
            packet = None  # A changed assignment still needs a real final response.
        need(not packet or "model" not in packet or self.args.launch_model == MODEL, "EDIT_MODEL_MISMATCH")
        if not resume:
            sent = direct.handoff(self.client, packet, self.args)
            self.auth.record(n, "intent", key+"/direct", sent, records=records)
        answer = direct.receive(self.args, key, sent, resume=resume)
        if answer is None:
            return None
        self.check()
        if not packet or sha(data(packet)) != sent["input_sha256"]:
            need(answer.get("verdict") == "hold" and answer.get("reason"), "CHANGED_INPUT_HOLD_REQUIRED")
            return answer
        need(self.current()["basis"] == packet["basis"], "STALE_BASE")
        row, notes, _ = self.auth.target(n)
        need(state(row)[0] == self.role+"-running" and row["state"] == "open", "ISSUE_STAGE_CHANGED")
        if subject(row, notes) != claim["result"]["subject"] and answer.get("verdict") not in ("hold", "revise"):
            return dict(verdict="hold", reason="ISSUE_CONTENT_CHANGED")
        try:
            return self.accept(self.actor, packet, key, answer)
        except ValueError as exc:
            reason = incompatibility(exc)
            if not reason:
                raise
            return dict(verdict="hold", reason=reason)

    def route(self, role):
        return dict(status="handoff" if role in self.rules["actors"].values() else "unavailable", role=role)

    def step(self):
        self.check()
        key, self.resume = self.resume, None
        blocked = None

        def edit_allowed(n):
            nonlocal blocked
            if self.args.launch_model == MODEL:
                return True
            if n in self.rules.get("astra_only", []) or retry_edit(self.auth.target(n)[2]):
                blocked = blocked or n
                return False
            return True

        if key is None:
            active = self.auth.running()
            if active:
                return dict(status="busy", issue=active["number"], stage=state(active)[0])
            offer = self.auth.offer(edit_allowed)
            if not offer:
                if blocked:
                    return dict(status="model_mismatch", issue=blocked, started=False)
                return reconsider.step(self) or inspection.step(self)
            if offer["role"] != self.role:
                return self.route(offer["role"])
            key = offer["operation"]
        need(re.fullmatch(r"[1-9][0-9]*:[0-9a-f]{32}", key), "ISSUE_SELECTED_HANDLE")
        n = key.split(":")[0]
        operation = key+"/result"
        records = self.auth.target(n)[2] if self.auth.selected != key else []
        if self.auth.selected != key:
            claim = last(records, "claim")
            need(claim and claim["operation"] == key and claim["result"].get("direct") is True
                 and claim["result"]["actor"] == self.actor and claim["result"]["role"] == self.role,
                 "DIRECT_CLAIM_REQUIRED")
            if self.role == "edit" and claim["result"].get("launch_model") != self.args.launch_model:
                return dict(status="model_mismatch", issue=n, started=False)
        work = next((r for r in records if r.get("operation") == operation), None)
        if work:
            answer = work["result"]["result"]
        else:
            if self.role == "edit" and (retry_edit(records) or n in self.rules.get("astra_only", [])):
                if self.args.launch_model != MODEL:
                    return dict(status="model_mismatch", issue=n, started=False)
            print(data(dict(operation=key)).decode(), file=sys.stderr, flush=True)
            selected = self.auth.claim(self.actor, key, edit_allowed=edit_allowed,
                                       launch_model=self.args.launch_model,
                                       edit_blocked=retry_edit if self.args.launch_model != MODEL else None)
            answer = self.exchange(key, selected)
            if answer is None:
                return dict(status="awaiting_confirmed_stop" if self.role == "edit" else "pending",
                            operation=key)
        row = self.auth.finish(self.actor, n, operation, answer)
        after = state(row)[0]
        return dict(status="finished", issue=n, stage=after)


def run(client, args):
    fd = os.open(client.model.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        serial = Workflow(client, args)
        serial.current()
        while True:
            result = serial.step()
            print(data(result).decode(), flush=True)
            if args.once or result["status"] != "finished":
                return result
    finally:
        os.close(fd)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--once", action="store_true")
    parser.add_argument("--same-work", action="store_true", help="use the current registered local actor over stdio")
    parser.add_argument("--actor")
    parser.add_argument("--launch-model", help="Model selected by the trusted launcher")
    parser.add_argument("--stage", choices=("issue", "research", "plan", "edit", "review"))
    parser.add_argument("--workspace")
    parser.add_argument("--reserve-bytes", type=int, default=0)
    parser.add_argument("--resume", metavar="ISSUE:JOB")
    args = parser.parse_args(argv)
    if not (args.live and args.actor):
        parser.error("requires --live and --actor")
    project = load(args.config)
    if project.launch is not None:
        from .settings import configure
        configure(project, args)
    if not (args.stage and args.workspace):
        parser.error("legacy config requires --stage and --workspace")
    run(GitHub(True, project), args)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
