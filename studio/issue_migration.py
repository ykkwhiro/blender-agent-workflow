"""Explicit, offline preparation of old ledger history for Issue migration.

The normal Issue worker imports no part of this module. Inspect old Git
history only for migration or separately requested troubleshooting.
"""
from copy import deepcopy
from .api import need
from . import ledger
from .issue_authority import encode, labels, stage_label, priority_label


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
    current = {"project": board["project"], "basis": deepcopy(board["basis"])}
    if "protected" in board:
        current["protected"] = deepcopy(board["protected"])
    return {"project_current": current, "issues": result}
