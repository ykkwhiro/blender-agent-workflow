"""Run one serial Issue step in a trusted host. No ticket database or legacy fallback."""
import argparse
import fcntl
from importlib.metadata import entry_points
import os
import tempfile

from studio import issue_artifacts as artifacts, ticket_links
from studio.api import data, digest as file_digest, jsonfile, need, sha
from studio.hold_retry import FIELD, MODEL
from studio.issue_authority import IssueAuthority, MARK, PRIORITIES, last, state, subject
from studio.issue_client import GitHub
from studio.project import load


PROMPTS = {
    "inspection": "Inspect as instructed. Return findings with title, problem, reference and priority (high, medium, low).",
    "research": "Find relevant papers, articles and forum sources. Return verdict studied, reference and reason (findings and limits), or hold and reason. Do not edit.",
    "plan": "Use the ticket and study. Return verdict ready, method, scope, operation_types and acceptance, or hold and reason. Do not edit.",
    "edit": "Implement this plan only on an isolated copy. Return result, evidence and patch or candidate with changed scope. To hold, give verdict hold, reason and editing_stopped true.",
    "review": "Independently compare both images with the reference and acceptance criteria. Return verdict pass, revise or hold and result with reasons.",
}


OVERALL = "Inspect the updated model as a whole, including the full face when present (overall)."


def retry_edit(records):
    """Only a recorded hold or an already-bound legacy retry changes the model."""
    for record in records:
        result = record.get("result", {})
        if record["kind"] == "work" and result["result"].get("verdict") in ("hold", "revise"):
            return True
        if record["kind"] == "approval" and result.get("approved") is False:
            return True
        if record["kind"] == "legacy":
            event = record["event"]
            if FIELD in event["job"] or event.get("attempt", {}).get("state") == "held":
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
    for reason in ("INSPECTION_BASIS_CHANGED", "DYNAMIC_TOPOLOGY", "DYNAMIC_INDEX_RANGE", "DYNAMIC_HAIR_DEPENDENCY",
                   "DYNAMIC_MESH_USERS", "DYNAMIC_PLAN_STALE", "REBASE_CONFLICT",
                   "OLD_VALUE_OR_DEPENDENCY_CHANGED", "MESH_REQUIRED", "SHAPE_KEY_REQUIRED",
                   "BLOCK_TEXT_CHANGED", "WHOLE_PREFLIGHT", "FILE_REQUIRED", "EXPLICIT_ARTIFACT_REQUIRED",
                   "ISSUE_CONTENT_CHANGED", "ACCEPTANCE_REQUIRED", "PRIOR_WORK_REQUIRED"):
        if message.startswith(reason) or (message.startswith(("DYNAMIC_FAILED ", "BLENDER_DELTA_FAILED "))
                                         and "ValueError: " + reason in message):
            return reason


class Serial:
    def __init__(self, client, port):
        self.client, self.port = client, port
        project = client.project
        self.path = client.model.root / "project_current.json"
        self.auth = IssueAuthority(client, project.owner, serial_writer=True,
                                   worker_roles=port.worker_roles, publish=self.publish)

    def current(self):
        value = jsonfile(self.path)
        need(value["project"] == self.client.project.identity, "PROJECT_CHANGED")
        if "protected" in value:
            self.client.model.protected = value["protected"]
        return value

    def create(self, n, key, title, body, role, priority):
        """An unknown POST must be reconciled, never blindly repeated."""
        payload = dict(title=title, body=body, labels=["workflow:"+role+"-ready", "priority:"+priority])
        records = self.auth.target(n)[2]
        if any(r.get("operation") == key for r in records):
            return
        need(not any(r.get("operation") == key+"/post" for r in records), "ISSUE_CREATE_UNCONFIRMED")
        self.auth.record(n, "intent", key+"/post", {"sha256":sha(data(payload))})
        row = self.client.api("issues", "POST", payload)
        need(row["body"] == body and row["title"] == title and row["state"] == "open"
             and state(row) == (role+"-ready", priority), "ISSUE_CREATE_UNCONFIRMED")
        self.auth.record(n, "created", key, {"number":row["number"]})

    def publish(self, n, claim, records, result):
        proof = previous(records, "edit")
        base, candidate = proof["basis"], proof["candidate"]
        receipt = artifacts.verify(self.client, proof)
        need(proof["worker"] != claim["result"]["actor"] and
             result["quality_sha256"] == receipt, "REVIEW_BINDING")
        key = claim["operation"]
        binding = dict(issue=n, job=key, project=self.client.project.identity,
                       candidate=candidate, basis=base, review=claim["result"]["actor"])
        digest = sha(data([binding, result, proof]))
        prior = last(records, "approval")
        if prior and prior["operation"] == key+"/approval":
            need(prior["result"]["digest"] == digest, "APPROVAL_CHANGED")
            approved = prior["result"]["approved"]
        else:
            approved = self.port.approved(binding, digest)
            if approved is None:
                return None
            need(type(approved) is bool, "OWNER_DECISION")
            self.auth.record(n, "approval", key+"/approval", dict(digest=digest, approved=approved,
                             reason="Approved" if approved else "Owner declined"))
        if not approved:
            return False
        current = self.current()
        need(current["basis"] in (base, candidate), "STALE_BASE")
        row, notes, _ = self.auth.target(n)
        need(subject(row, notes) == claim["result"]["subject"] and state(row)[0] == "review-running",
             "ISSUE_CONTENT_CHANGED")
        need(artifacts.materials(self.client, row, [c["body"] for c in notes
             if not c["body"].startswith(MARK) and c["user"]["login"] == self.client.project.owner])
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
        self.create(n, key+"/overall", "Overall inspection", OVERALL + "\n"
                    + candidate["model_sha256"], "inspection", "high")
        return True

    def packet(self, selected, claim, base):
        issue, notes, records = (selected[k] for k in ("issue","comments","records"))
        role = selected["role"]
        if role == "inspection" and (issue["title"] == "Overall inspection" or
                                     issue["body"].startswith(OVERALL)):
            need(issue["body"].strip().splitlines()[-1:] == [base["model_sha256"]],
                 "INSPECTION_BASIS_CHANGED")
        version = subject(issue, notes)
        need(version == claim["result"]["subject"], "ISSUE_CONTENT_CHANGED")
        corrections = [c["body"] for c in notes if not c["body"].startswith(MARK)
                       and c["user"]["login"] == self.client.project.owner]
        material = artifacts.materials(self.client, issue, corrections)
        packet = dict(job=claim["operation"].split(":")[1], role=role, issue=issue["number"],
                      title=issue["title"], body=issue["body"], corrections=corrections,
                      prompt=PROMPTS[role], basis=base, materials=material,
                      sources=[r["value"] for r in records if r["kind"] == "sources"])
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
            if self.client.project.component:
                self.client.delta().preflight(base)
            dynamic, _ = artifacts.footprint(self.client, base, plan)
            if dynamic:
                packet["dynamic"] = dynamic
            if retry_edit(records):
                packet["model"] = MODEL
        if role == "review":
            proof = previous(records, "edit")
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

    def perform(self, actor, packet, key):
        role = packet["role"]
        digest = sha(data(packet))
        receipt = self.port.exchange(actor, key, packet)
        if receipt is None:
            return None
        need(receipt["actor"] == actor and receipt["operation"] == key and
             receipt["input_sha256"] == digest and digest == sha(data(packet)) and
             receipt["result_sha256"] == sha(data(receipt["answer"])), "HOST_BINDING")
        if role == "edit" and "model" in packet:
            need(receipt.get("actual_model") == packet["model"] == MODEL, "ASTRA_MODEL_UNVERIFIED")
        need(self.current()["basis"] == packet["basis"], "STALE_BASE")
        try:
            return self.accept(actor, packet, key, receipt)
        except ValueError as exc:
            reason = incompatibility(exc)
            if not reason:
                raise
            return dict(verdict="hold", reason=reason)

    def accept(self, actor, packet, key, receipt):
        role = packet["role"]
        answer = receipt["answer"]
        need(type(answer) is dict, "ISSUE_RESULT")
        verdict = answer.get("verdict")
        if verdict in ("hold", "revise"):
            need(role != "edit" or answer.get("editing_stopped") is True, "EDIT_STOP_REQUIRED")
            return answer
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
            _, fingerprint = artifacts.footprint(self.client, packet["basis"], answer)
            if fingerprint:
                answer["geometry"] = fingerprint
        elif role == "edit":
            need(set(answer) <= {"result","evidence","patch","candidate","changed"}, "EDIT_FIELDS")
            def integrate(base, row, job):
                return self.integrate(key, receipt["result_sha256"], base, row, job)
            return dict(artifacts.stage(self.client, packet, answer, integrate=integrate),
                        worker=actor, verdict="submitted", actual_model=receipt.get("actual_model"),
                        materials=packet["materials"])
        elif role == "review":
            need(set(answer) == {"verdict","result"} and verdict == "pass" and answer.get("result"), "REVIEW_RESULT")
            answer = dict(answer, quality_sha256=packet["quality_sha256"])
        elif role == "inspection":
            need(set(answer) == {"findings"}, "FINDINGS")
            findings = answer["findings"]
            need(type(findings) is list and len(findings) <= self.client.project.workflow["max_findings"],
                 "FINDINGS")
            for i, finding in enumerate(findings):
                need(finding["priority"] in PRIORITIES and all(finding[k].strip() for k in
                     ("title","problem","reference")), "FINDING")
                self.create(str(packet["issue"]), key+"/finding/"+str(i), finding["title"],
                            finding["problem"]+"\n参照: "+finding["reference"], "research", finding["priority"])
            answer = dict(answer, verdict="inspected")
        return dict(answer, materials=packet["materials"])

    def step(self):
        self.client.authorize()
        offer = self.port.selected()
        resume = offer is not None
        if offer is None:
            offer = self.auth.offer()
            if not offer:
                return dict(status="idle")
            actor = self.port.select(offer)
            if actor is None:
                return dict(status="unavailable", role=offer["role"])
            offer = dict(offer, actor=actor)
            need(self.port.selected() == offer, "SELECTION_UNCONFIRMED")
        actor, key = offer["actor"], offer["operation"]
        n = key.split(":")[0]
        role = self.auth.role(actor)
        need(role == offer["role"], "ISSUE_ROLE")
        operation = key+"/result"
        records = self.auth.target(n)[2] if resume else []
        work = next((r for r in records if r.get("operation") == operation), None)
        if work:
            answer = work["result"]["result"]
        else:
            selected = self.auth.claim(actor, key)
            claim = last(selected["records"], "claim")
            base = self.current()["basis"]
            delivery = key + "/edit"
            sent = next((r for r in selected["records"] if r.get("operation") == delivery), None)
            try:
                packet = self.packet(selected, claim, base)
                if role == "edit":
                    if sent:
                        need(sent["result"]["input_sha256"] == sha(data(packet)), "ISSUE_CONTENT_CHANGED")
                    else:
                        self.auth.record(n, "intent", delivery, dict(input_sha256=sha(data(packet))),
                                         records=selected["records"])
            except ValueError as exc:
                reason = incompatibility(exc)
                if not reason:
                    raise
                answer = dict(verdict="hold", reason=reason)
                if role == "edit" and sent:
                    # Never exchange a changed packet or release a possibly active edit.
                    stopped = getattr(self.port, "confirmed_stop", None)
                    if not callable(stopped) or stopped(actor, key, sent["result"]["input_sha256"]) is not True:
                        return dict(status="awaiting_confirmed_stop", issue=n)
                    answer["editing_stopped"] = True
            else:
                answer = self.perform(actor, packet, key)
            if answer is None:
                return dict(status="waiting", issue=n)
        row = self.auth.finish(actor, n, operation, answer)
        stage = state(row)[0]
        if stage == "review-running":
            return dict(status="operator_approval_required", issue=n)
        self.port.ack(key)
        need(self.port.selected() is None, "HOST_ACK_UNCONFIRMED")
        return dict(status="finished", issue=n, stage=stage)


def run(client, port, once=False):
    need(port.project == client.project.identity and port.serial_writer is True, "HOST_REQUIRED")
    fd = os.open(client.model.root, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        serial = Serial(client, port)
        serial.current()
        while True:
            result = serial.step()
            print(data(result).decode(), flush=True)
            if once or result["status"] != "finished":
                return result
    finally:
        os.close(fd)


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--config", required=True)
    parser.add_argument("--live", action="store_true")
    parser.add_argument("--once", action="store_true")
    args = parser.parse_args(argv)
    plugins = list(entry_points(group="blender_workflow.host", name="native"))
    if not args.live or len(plugins) != 1:
        print(data(dict(status="host_unavailable" if args.live else "live_required", started=False)).decode())
        return 2
    project = load(args.config)
    port = plugins[0].load()(project.identity)
    need(getattr(port, "issue_serial_v1", False) is True, "ISSUE_HOST_UNAVAILABLE")
    run(GitHub(True, project), port, args.once)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
