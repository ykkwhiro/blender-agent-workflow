"""Single writer. Workflow labels are current state, comments are evidence."""
from uuid import uuid4
from copy import deepcopy
from urllib.parse import urlencode
from studio.api import data, need, sha

STAGES = ("inspection-ready", "inspection-running", "research-ready", "research-running", "plan-ready", "plan-running",
          "edit-ready", "edit-running", "review-ready", "review-running",
          "held", "deferred", "completed", "duplicate")
PRIORITIES = ("high", "medium", "low")
ROLES = ("inspection", "research", "plan", "edit", "review")
START = {r + "-ready": r + "-running" for r in ROLES}
END = {r + "-running": {s, "held"} for r, s in
       (("inspection", "completed"), ("research", "plan-ready"), ("plan", "edit-ready"),
        ("edit", "review-ready"), ("review", "completed"))}
TRANSITIONS = {**{k: {v} for k, v in START.items()}, **END}
TRANSITIONS["held"] = {"research-ready"}
TRANSITIONS["review-running"] = {"completed", "held", "edit-ready"}
NOTE = "<!-- work-note -->\n"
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
    from studio.api import unique
    need(body.startswith(MARK), "ISSUE_RECEIPT")
    record = json.loads(body[len(MARK):], object_pairs_hook=unique)
    need(encode(record) == body, "ISSUE_RECEIPT")
    return record

def subject(issue, notes):
    return sha(data([issue["title"], issue["body"],
                     [n["body"] for n in notes if not n["body"].startswith((MARK, NOTE))]]))


def last(records, kind):
    return next((r for r in reversed(records) if r["kind"] == kind), None)


class IssueAuthority:
    """Read and advance a selected Issue using filtered API calls.

    Labels are the only current stage/priority. Comments are work history,
    not a state machine or a second status record. No job ledger is written. Serial
    writer scope must be enforced by the caller/host, not by GitHub.
    """
    def __init__(self, client, owner, *, serial_writer=False, worker_roles=None, publish=None):
        self.client, self.owner, self.serial_writer = client, owner, serial_writer
        # Project configuration, not ticket state or another job ledger.
        config = {} if worker_roles is None else worker_roles
        need(isinstance(config, dict) and all(isinstance(a, str) and a and r in ROLES
                    for a, r in config.items()), "ISSUE_WORKER_ROLE_CONFIG")
        self.worker_roles = dict(config)
        self.publish = publish
        self.selected = None

    def role(self, actor):
        need(isinstance(actor, str) and actor in self.worker_roles, "ISSUE_WORKER_NOT_REGISTERED")
        return self.worker_roles[actor]

    def matches(self, stage, priority=None):
        wanted = [stage_label(stage)] + ([priority_label(priority)] if priority else [])
        page = 1
        while True:
            query = urlencode(dict(state="open", labels=",".join(wanted), sort="created",
                                   direction="asc", per_page=1, page=page))
            rows = self.client.api("issues?" + query)
            need(type(rows) is list and len(rows) <= 1, "ISSUE_PAGE")
            if not rows:
                return
            row = rows[0]
            if "pull_request" not in row:
                name, rank = state(row)
                need(name == stage and (not priority or priority == rank), "ISSUE_FILTER_MISMATCH")
                yield row
            page += 1

    def first(self, stage, priority=None):
        return next(self.matches(stage, priority), None)

    def running(self):
        for stage in START.values():
            row = self.first(stage)
            if row:
                return row

    def select(self, edit_allowed):
        for role in ("review", "edit", "plan", "research", "inspection"):
            for rank in PRIORITIES:
                for row in self.matches(role+"-ready", rank):
                    if role != "edit" or edit_allowed(str(row["number"])):
                        return row
        return None

    def offer(self, edit_allowed):
        """Return the selected handle to the sole host BEFORE the first mutation."""
        issue = self.select(edit_allowed)
        if issue:
            role = state(issue)[0].removesuffix("-ready")
            self.selected = str(issue["number"]) + ":" + uuid4().hex
            return dict(role=role, operation=self.selected)

    def claim(self, actor, operation, *, edit_allowed, launch_model=None, edit_blocked=None):
        need(self.serial_writer, "ISSUE_SINGLE_WRITER_REQUIRED")
        role = self.role(actor)
        n, sep, key = operation.partition(":")
        need(sep and key and n.isdecimal() and str(int(n)) == n, "ISSUE_SELECTED_HANDLE")
        before = role + "-ready"
        issue, notes, records = self.target(n)
        if role == "edit" and edit_blocked is not None:
            need(not edit_blocked(records), "EDIT_MODEL_MISMATCH")
        current = state(issue)[0]
        need(issue["state"] == "open" and current in (before, START[before]), "ISSUE_STAGE_CHANGED")
        hit = next((r for r in records if r.get("operation") == operation and r["kind"] == "claim"), None)
        if hit:
            if role == "edit":
                need(hit["result"].get("launch_model") == launch_model, "EDIT_MODEL_MISMATCH")
            need(hit == last(records, "claim") and hit["result"]["actor"] == actor
                 and hit["result"]["role"] == role and hit["result"].get("direct", False) is True, "ISSUE_OPERATION_CONFLICT")
        else:
            need(current == before, "ISSUE_STAGE_CHANGED")
        if current == before and self.selected != operation:
            next_row = self.select(edit_allowed)
            need(not self.running() and next_row and str(next_row["number"]) == n, "ISSUE_BUSY")
        if not hit:
            binding = dict(actor=actor, role=role, subject=subject(issue, notes))
            if role == "edit":
                binding["launch_model"] = launch_model
            binding["direct"] = True
            self.record(n, "claim", operation, binding, records=records)
        self.selected = None
        self.set_stage(n, before, START[before])
        issue, notes, records = self.target(n)
        return dict(role=role, issue=issue, comments=notes, records=records)

    def finish(self, actor, n, operation, result):
        need(self.serial_writer, "ISSUE_SINGLE_WRITER_REQUIRED")
        role = self.role(actor)
        issue, notes, records = self.target(n)
        claim = last(records, "claim")
        need(claim and claim["result"]["actor"] == actor and claim["result"]["role"] == role,
             "ISSUE_RESULT_ROLE_OR_ACTOR")
        need(isinstance(result, dict) and operation == claim["operation"] + "/result", "ISSUE_RESULT")
        verdict = result.get("verdict")
        stop = verdict in ("hold", "revise")
        if stop:
            need(str(result.get("reason") or result.get("result") or "").strip(), "ISSUE_HOLD_REASON")
        else:
            need(verdict == dict(inspection="inspected", research="studied", plan="ready",
                                 edit="submitted", review="pass")[role], "ISSUE_VERDICT")
        before = role + "-running"
        after = "held" if stop else next(s for s in END[before] if s != "held")
        if verdict == "revise":
            need(role == "review", "REVIEW_ONLY")
            # Only count earlier reviews in this attempt, never a replay of this operation.
            after = "edit-ready"
            for r in reversed(records):
                if r["kind"] == "reconsider":
                    break
                if (r.get("operation") != operation and r["kind"] == "work"
                        and r["result"]["role"] == "review" and r["result"]["result"]["verdict"] == "revise"):
                    after = "held"
                    break
        expected = dict(actor=actor, role=role, result=result, subject=claim["result"]["subject"])
        current = state(issue)[0]
        known = next((r for r in records if r.get("operation") == operation), None)
        if known:
            need(known["kind"] == "work" and known["result"] == expected, "ISSUE_OPERATION_CONFLICT")
            if current in (after, "held"):
                return issue
        need(current == before and issue["state"] == "open", "ISSUE_STAGE_CHANGED")
        if not stop and role == "review":
            need(callable(self.publish), "ISSUE_APPROVAL_REQUIRED")
        self.record(n, "work", operation, expected, records=records)
        issue, notes, records = self.target(n)
        if after != "held" and subject(issue, notes) != claim["result"]["subject"]:
            self.record(n, "notice", operation + "/changed", {"reason":"ISSUE_CONTENT_CHANGED"})
            after = "held"
        elif not stop and role == "review":
            self.publish(n, claim, records, result)
        return self._set_stage(n, before, after)

    def get_issue(self, n):
        n = str(n)
        need(n.isdecimal() and int(n) > 0, "ISSUE_NUMBER")
        issue = self.client.api("issues/" + n)
        need(str(issue["number"]) == n and "pull_request" not in issue, "ISSUE_NUMBER")
        return issue

    def target(self, n):
        n = str(n)
        issue = self.get_issue(n)
        notes = list(self.client.pages("issues/" + n + "/comments"))
        records = []
        for note in notes:
            if note.get("user", {}).get("login") == self.owner and note["body"].startswith(MARK):
                r = decode(note["body"])
                need(r["issue"] == n, "ISSUE_RECEIPT_WRONG_TICKET")
                records.append(r)
        return issue, notes, records

    def record(self, n, kind, operation, result, *, records=None):
        """Append work history once for the same submission; no status fields."""
        need(self.serial_writer, "ISSUE_SINGLE_WRITER_REQUIRED")
        need(kind in ("claim", "work", "notice", "adopted", "created", "intent", "reconsider"), "ISSUE_RECORD_KIND")
        need(isinstance(operation, str) and operation and isinstance(result, dict), "ISSUE_OPERATION")
        n = str(n)
        record = {"kind": kind, "issue": n, "operation": operation, "result": deepcopy(result)}
        body = encode(record)
        if records is None:
            _, _, records = self.target(n)
        hits = [r for r in records if r.get("operation") == operation]
        if hits:
            need(hits == [record], "ISSUE_OPERATION_CONFLICT")
            return
        ack = self.client.api("issues/" + n + "/comments", "POST", {"body": body})
        need(ack.get("body") == body and ack.get("user", {}).get("login") == self.owner,
             "ISSUE_COMMENT_UNCONFIRMED")

    def set_stage(self, n, before, after):
        need(after != "completed", "ISSUE_FINISH_REQUIRED")
        return self._set_stage(n, before, after)

    def _set_stage(self, n, before, after):
        """Change only the selected Issue's workflow label, not its history.

        Read current state straight from GitHub, never reconstruct it from
        comments, a ledger, or a previously stored local stage. Preserve
        unrelated labels and the priority. The repeated same update is safe.
        """
        need(self.serial_writer, "ISSUE_SINGLE_WRITER_REQUIRED")
        need(after in TRANSITIONS.get(before, ()), "ISSUE_TRANSITION")
        n = str(n)
        issue = self.get_issue(n)
        current, _ = state(issue)
        if current == after:
            need(after != "completed" or issue["state"] == "closed", "ISSUE_LABEL_UPDATE_UNCONFIRMED")
            return issue
        need(current == before and issue["state"] == "open", "ISSUE_STAGE_CHANGED")
        new_labels = [v for v in labels(issue) if not v.startswith("workflow:")] + [stage_label(after)]
        updated = self.client.api("issues/" + n, "PATCH", {"labels": new_labels} | ({"state": "closed"} if after == "completed" else {}))
        need(state(updated)[0] == after and set(labels(updated)) == set(new_labels)
             and (after != "completed" or updated["state"] == "closed"),
             "ISSUE_LABEL_UPDATE_UNCONFIRMED")
        return updated
