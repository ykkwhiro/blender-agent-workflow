"""Read-only offline migration preview. Never imported by the live runner."""
import argparse
from pathlib import Path
from copy import deepcopy
from studio.api import data, jsonfile, sha, need
from .transition import labels, stage_label, priority_label, state, encode
from .project import load


def receipt(board, key, project):
    row = join(board["ledger"]["events"][key])
    raw = (project.cfg["record_marker"] + "\n" + project.cfg["record_label"] + " • "
           + row["event"] + " / " + row["state"] + "\n\n```json\n"
           + data(row).decode() + "\n```")
    need(sha(raw.encode()) == key, "LEDGER_RECEIPT")
    return row


FIELDS = {
    "ticket": {"issue", "source", "priority", "finding_id", "inspection_event"},
    "decision": {"screen_actor", "screen_source", "screening", "match", "related",
                 "screen_subject_sha256", "screen_retry_proof", "screen_target_signature"},
    "attempt": {"state", "thread", "seq", "event", "at", "reason"},
    "reservation": {"scope", "resources", "dynamic", "released", "release_proof"},
    "artifact": {"patch_sha256", "worker_basis", "worker", "worker_job", "candidate",
                 "candidate_guard", "integration_job", "evidence", "result", "quality_receipt",
                 "inspection", "reviewer", "verdict", "quarantine"},
}


def split(row):
    remaining = deepcopy(row)
    event = {name: {k: remaining.pop(k) for k in fields if k in remaining}
             for name, fields in FIELDS.items()}
    event["job"] = remaining
    event["ticket"]["status"] = {
        "held": "blocked", "reviewed": "resolved", "duplicate": "duplicate"
    }.get(row["state"], "open")
    return event


def join(event):
    row = {}
    for section in (*FIELDS, "job"):
        for k, value in event[section].items():
            if section == "ticket" and k == "status":
                continue
            need(k not in row, "LEDGER_COLLISION")
            row[k] = deepcopy(value)
    need(data(split(row)) == data(event), "LEDGER_DOMAIN")
    return row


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
        row = receipt(board, h, project)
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
        row = receipt(board, head, project) if head else {}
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
    current = {"project": board["project"], "basis": deepcopy(board["basis"])}
    if "protected" in board:
        current["protected"] = deepcopy(board["protected"])
    return {"project_current": current, "issues": result}


def preview(project, issues, current=None, board=None, deferred=()):
    rows = {n:r for n,r in issues.items() if "pull_request" not in r}
    need(rows and all(str(r["number"]) == n and r["state"] in ("open", "closed")
                      and type(r["notes"]) is list and r["comments"] == len(r["notes"])
                      for n,r in rows.items()), "INCOMPLETE_EXPORT")
    marked = [r for r in rows.values() if any(x.startswith("workflow:") for x in labels(r))]
    result = dict(project=project.identity, snapshot_sha256=sha(data(issues)), changes={})
    if marked:
        need(len(marked) == len(rows), "PARTIAL_MIGRATION")
        for row in marked:
            state(row)
        need(current and current["project"] == project.identity and current.get("basis"), "CURRENT_REQUIRED")
        return dict(result, status="already_migrated", checked=len(rows))
    need(board and current is None, "LEGACY_BOARD_REQUIRED_OR_CURRENT_EXISTS")
    plan = migration_plan(project, board, rows, deferred=set(deferred))
    for n, change in plan["issues"].items():
        row = rows[n]
        seen = {c["body"] for c in row["notes"] if c["user"]["login"] == project.owner}
        change["comments_to_append"] = [s for s in change["comments_to_append"] if s not in seen]
        change["before"] = dict(labels=labels(row), state=row["state"])
        result["changes"][n] = change
    return dict(result, status="preview", project_current=plan["project_current"],
                board_sha256=sha(data(board)))


def main():
    p = argparse.ArgumentParser(description=__doc__)
    p.add_argument("--config", required=True)
    p.add_argument("--issues", required=True)
    p.add_argument("--board")
    p.add_argument("--defer", action="append", default=[])
    args = p.parse_args()
    project = load(args.config)
    path = Path(project.model["root"])/"project_current.json"
    print(data(preview(project, jsonfile(Path(args.issues)), jsonfile(path) if path.exists() else None,
                       jsonfile(Path(args.board)) if args.board else None, args.defer)).decode())


if __name__ == "__main__":
    main()
