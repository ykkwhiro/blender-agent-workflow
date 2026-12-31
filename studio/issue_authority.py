"""Experimental issue-only storage. No queue.json dependency in normal reads.

One authorized serial writer only. GitHub Issues has no transactional
label/comment update; result comment is appended first, then its label
transition is reconciled before the next dispatch. This adapter is not yet
wired into the production Blender runner.
"""
from copy import deepcopy
from urllib.parse import urlencode
from .api import data, need, sha
from . import ledger

STAGES = ("research-ready", "research-running", "plan-ready", "plan-running",
          "edit-ready", "edit-running", "review-ready", "review-running",
          "held", "deferred", "completed", "duplicate")
PRIORITIES = ("high", "medium", "low")
ROLES = ("research", "plan", "edit", "review")
START = {r + "-ready": r + "-running" for r in ROLES}
END = {r + "-running": {s, "held"} for r, s in
       (("research", "plan-ready"), ("plan", "edit-ready"),
        ("edit", "review-ready"), ("review", "completed"))}
TRANSITIONS = {**{k: {v} for k, v in START.items()}, **END}
MARK = "<!-- issue-authority:v1 -->\n"

def stage_label(stage):
    need(stage in STAGES, "ISSUE_STAGE")
    return "workflow:" + stage

def priority_label(priority):
    need(priority in PRIORITIES, "ISSUE_PRIORITY")
    return "priority:" + priority

def labels(issue):
    return [x["name"] if isinstance(x, dict) else x for x in issue["labels"]]

def state(issue):
    names = labels(issue)
    stages = [s for s in STAGES if stage_label(s) in names]
    priorities = [p for p in PRIORITIES if priority_label(p) in names]
    need(len(stages) == len(priorities) == 1, "ISSUE_LABEL_STATE")
    return stages[0], priorities[0]

def encode(record):
    # JSON carries original text verbatim, not through LLM summarization.
    body = MARK + data(record).decode()
    need(len(body.encode()) <= 65_000, "ISSUE_COMMENT_TOO_LARGE")
    return body

def decode(body):
    import json
    from .api import unique
    need(body.startswith(MARK), "ISSUE_RECEIPT")
    record = json.loads(body[len(MARK):], object_pairs_hook=unique)
    need(encode(record) == body, "ISSUE_RECEIPT")
    return record

def legacy_stage(row, issue):
    if row.get("state") == "duplicate":
        return "duplicate"
    if issue["state"] == "closed" or row.get("state") == "reviewed":
        return "completed"
    if row.get("state") in ("held", "failed"):
        return "held"
    if row.get("state") == "ready":
        return "edit-ready"
    if row.get("state") == "discovered":
        return "plan-ready" if row.get("study") else "research-ready"
    if not row or row.get("state") == "screened":
        return "research-ready"
    raise ValueError("ISSUE_MIGRATION_STATE " + str(row.get("state")))

def migration_plan(project, board, issues, *, deferred=()):
    """Read-only. Retain original Issue comments and all v4 per-ticket events.

    Issue labels encode current state and priority; historic receipts retain
    their original structured record. No project-wide ticket index is emitted.
    Open tickets without a legacy head are retained as research-ready.
    """
    need(board["version"] == 4 and board["project"] == project.identity,
         "ISSUE_MIGRATION_SOURCE")
    need(not board["active"] and board["pending"] is None, "ISSUE_MIGRATION_DRAIN")
    need(all(e.get("state") not in ("assigned", "running", "publishing")
             for e in board.get("inspection_events", {}).values()), "ISSUE_MIGRATION_INSPECTION_DRAIN")
    groups = {str(n): [] for n in issues}
    need(set(deferred) <= set(groups), "ISSUE_MIGRATION_DEFERRED")
    for h, event in board["ledger"]["events"].items():
        row = ledger.receipt(board, h, project)
        n = row["issue"]
        need(n in groups, "ISSUE_MIGRATION_MISSING")
        groups[n].append((row["seq"], h, deepcopy(event)))
    # Archive of inspection events without resulting tickets stays on the
    # immutable old Git ref; no ordinary runtime access to it.
    result = {}
    for n, issue in issues.items():
        if "pull_request" in issue:
            continue
        events = sorted(groups[n])
        head = board["heads"].get(n)
        need((not events and head is None) or (events and events[-1][1] == head),
             "ISSUE_MIGRATION_HEAD")
        row = ledger.receipt(board, head, project) if head else {}
        stage = legacy_stage(row, issue)
        if n in deferred and stage not in ('completed', 'duplicate'):
            stage = 'deferred'
        priority = {1: "high", 2: "medium", 3: "low"}.get(row.get("priority"))
        if not priority:
            priority = next((p for k, p in (("高", "high"), ("中", "medium"), ("低", "low"))
                             if "[" + k + "]" in issue.get("title", "")), "medium")
        history = [encode({"kind": "legacy", "issue": n, "receipt": h, "event": event})
                   for _, h, event in events]
        sources = deepcopy(board.get("research_sources_v1", {}).get(n))
        if sources is not None:
            history.append(encode({"kind": "sources", "issue": n, "value": sources}))
        # Preserve inspection provenance associated with this ticket.
        for k, e in board.get("inspection_events", {}).items():
            findings = [deepcopy(f) for f in e.get("findings", []) if str(f.get("issue")) == n]
            if findings:
                history.append(encode({"kind": "inspection", "issue": n, "inspection": k,
                                       "event": {a: deepcopy(b) for a, b in e.items() if a != "findings"},
                                       "findings": findings}))
        result[n] = {"labels": [x for x in labels(issue) if not x.startswith(("workflow:", "priority:"))]
                     + [stage_label(stage), priority_label(priority)],
                     "comments_to_append": history, "legacy_head": head}
    need(set(board["heads"]) <= set(result), "ISSUE_MIGRATION_MISSING")
    return {"project_current": {"project": board["project"], "basis": deepcopy(board["basis"])},
            "issues": result}

class IssueAuthority:
    """Read and advance a selected Issue using filtered API calls.

    Labels are the only current stage/priority. Comments are work history,
    including transition receipts. No global job ledger is written. Serial
    writer scope must be enforced by the caller/host, not by GitHub.
    """
    def __init__(self, client, owner, *, serial_writer=False, worker_roles=None):
        self.client, self.owner, self.serial_writer = client, owner, serial_writer
        # Project configuration, not ticket state or another job ledger.
        config = {} if worker_roles is None else worker_roles
        need(isinstance(config, dict) and all(isinstance(a, str) and a and r in ROLES
                    for a, r in config.items()), "ISSUE_WORKER_ROLE_CONFIG")
        self.worker_roles = dict(config)

    def role(self, actor):
        need(isinstance(actor, str) and actor in self.worker_roles, "ISSUE_WORKER_NOT_REGISTERED")
        return self.worker_roles[actor]

    def first(self, stage, priority=None):
        wanted = [stage_label(stage)] + ([priority_label(priority)] if priority else [])
        params = {"state": "open", "labels": ",".join(wanted), "sort": "created",
                  "direction": "asc", "per_page": 1}
        page = 1
        while True:
            rows = self.client.api("issues?" + urlencode(params | {"page": page}))
            need(type(rows) is list and len(rows) <= 1, "ISSUE_PAGE")
            if not rows:
                return None
            i = rows[0]
            if "pull_request" not in i:
                s, p = state(i)
                need(s == stage and (priority is None or priority == p), "ISSUE_FILTER_MISMATCH")
                return i
            page += 1

    def choose(self, actor):
        role = self.role(actor)
        # One active ticket across roles; filtered existence checks, no history read.
        for active in START.values():
            if self.first(active):
                return None
        for priority in PRIORITIES:
            candidate = self.first(role + "-ready", priority)
            if candidate:
                return candidate
        return None

    def claim(self, actor, operation):
        need(self.serial_writer, "ISSUE_SINGLE_WRITER_REQUIRED")
        role = self.role(actor)
        candidate = self.choose(actor)
        if candidate is None:
            return None
        n = str(candidate["number"])
        before = role + "-ready"
        self.transition(n, before, START[before], operation, {"actor": actor, "role": role})
        issue, notes, _ = self.target(n)
        # Only this Issue reaches the worker, never the filtered candidate list.
        return {"role": role, "issue": issue, "comments": notes}

    def finish(self, actor, n, operation, result, *, hold=False):
        role = self.role(actor)
        before = role + "-running"
        after = "held" if hold else next(s for s in END[before] if s != "held")
        _, _, receipts = self.target(n)
        last_claim = next((r for r in reversed(receipts)
                           if r.get("kind") == "transition" and r.get("from") == role + "-ready"
                           and r.get("to") == before), None)
        need(last_claim and last_claim["result"] == {"actor": actor, "role": role},
             "ISSUE_RESULT_ROLE_OR_ACTOR")
        need(isinstance(result, dict), "ISSUE_RESULT")
        return self.transition(n, before, after, operation,
                               {"actor": actor, "role": role, "result": result})

    def target(self, n):
        n = str(n)
        need(n.isdecimal() and int(n) > 0, "ISSUE_NUMBER")
        issue = self.client.api("issues/" + n)
        need(str(issue["number"]) == n and "pull_request" not in issue, "ISSUE_NUMBER")
        notes = list(self.client.pages("issues/" + n + "/comments"))
        # A human note can be created while reading. Never accept partial data.
        match = self.client.api("issues/" + n)
        need(issue == match and issue["comments"] == len(notes), "ISSUE_CHANGED")
        receipts = []
        for note in notes:
            if note.get("user", {}).get("login") == self.owner and note["body"].startswith(MARK):
                r = decode(note["body"])
                need(r["issue"] == n, "ISSUE_RECEIPT_WRONG_TICKET")
                receipts.append(r)
        return issue, notes, receipts

    def transition(self, n, before, after, operation, result):
        """Single authorized caller. Append history before changing label.

        A repeated operation recovers an interrupted label update, not a
        second write of the work result. Unknown errors stop the caller.
        """
        need(self.serial_writer, "ISSUE_SINGLE_WRITER_REQUIRED")
        need(after in TRANSITIONS.get(before, ()), "ISSUE_TRANSITION")
        need(isinstance(operation, str) and operation and isinstance(result, dict), "ISSUE_OPERATION")
        n = str(n)
        record = {"kind": "transition", "issue": n, "from": before, "to": after,
                  "operation": operation, "result": deepcopy(result)}
        body = encode(record)
        issue, _, receipts = self.target(n)
        current, _ = state(issue)
        hits = [r for r in receipts if r.get("operation") == operation]
        if hits:
            need(hits == [record] and receipts[-1] == record, "ISSUE_OPERATION_CONFLICT")
            if current == after:
                return issue
        else:
            need(current == before, "ISSUE_STAGE_CHANGED")
            # If an earlier transition comment was appended but not reflected,
            # recover that exact operation before creating a new one.
            last = next((r for r in reversed(receipts) if r["kind"] == "transition"), None)
            need(last is None or last["to"] == current, "ISSUE_TRANSITION_RECOVERY_REQUIRED")
            ack = self.client.api("issues/" + n + "/comments", "POST", {"body": body})
            need(ack.get("body") == body and ack.get("user", {}).get("login") == self.owner,
                 "ISSUE_COMMENT_UNCONFIRMED")
        fresh, _, receipts = self.target(n)
        need(state(fresh)[0] == before and receipts[-1] == record, "ISSUE_TRANSITION_RECOVERY_REQUIRED")
        new_labels = [v for v in labels(fresh) if not v.startswith("workflow:")] + [stage_label(after)]
        updated = self.client.api("issues/" + n, "PATCH", {"labels": new_labels} | ({"state": "closed"} if after == "completed" else {}))
        need(state(updated)[0] == after and set(labels(updated)) == set(new_labels)
             and (after != "completed" or updated["state"] == "closed"),
             "ISSUE_LABEL_UPDATE_UNCONFIRMED")
        return updated
