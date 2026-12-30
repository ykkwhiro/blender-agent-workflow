"""Version 4 authority. Immutable domain events, with a compatibility row codec.

One owner-authorized host writes the private first-parent chain. A separate
host-only witness pins the actual Git commit and exact bytes before ref CAS.
Issue comments remain authoritative for all pre-migration evidence only.
"""
from copy import deepcopy
import os
import re
from pathlib import Path
from tempfile import NamedTemporaryFile

from .api import data, need, sha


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


def views(board, excluded=()):
    """Current ticket facts and references without execution/grant fields."""
    events = board["ledger"]["events"]
    tickets, decisions, artifacts = {}, {}, {}
    visible = ((h,e) for h,e in events.items() if e["ticket"]["issue"] not in excluded)
    for h, event in sorted(visible, key=lambda item: item[1]["attempt"]["seq"]):
        ticket = event["ticket"]
        n = ticket["issue"]
        tickets.setdefault(n, {}).update(ticket)
        d = event["decision"]
        if d.get("screen_actor") and d.get("match") and d.get("screen_source"):
            decisions[n] = {"receipt": h, "source": d["screen_source"],
                            "match": d["match"], "related": d.get("related")}
        artifact = event["artifact"]
        if artifact.get("patch_sha256") or artifact.get("candidate"):
            artifacts[n] = {"receipt": h, "patch_sha256": artifact.get("patch_sha256"),
                            "candidate": artifact.get("candidate")}
    return {"tickets": tickets, "decision_history_heads": decisions,
            "artifact_history_heads": artifacts}


def receipt(board, key, project):
    from .issue_store import encode
    row = join(board["ledger"]["events"][key])
    need(sha(encode(row, project).encode()) == key, "LEDGER_RECEIPT")
    return row


def append(board, row, project):
    from .issue_store import encode
    h = sha(encode(row, project).encode())
    events = board["ledger"]["events"]
    need(h not in events and board["heads"][row["issue"]] == h, "LEDGER_APPEND")
    events[h] = split(row)
    board["display_outbox"][h] = "waiting"


def read(board, issues, project):
    from .durable import owner_receipt_key
    ledger = board["ledger"]
    need(board["pending"] is None and set(ledger) == {"origin", "events"}
         and ledger["origin"]["project"] == board["project"], "LEDGER_SCHEMA")
    legacy = ledger["origin"]["notes"]
    for n, keys in legacy.items():
        matches = {}
        for note in issues[n]["notes"]:
            if note["user"]["login"] == project.owner:
                key = list(owner_receipt_key(n, note))
                matches.setdefault(key[3], []).append(key)
        need(all(matches.get(key[3]) == [key] for key in keys), "LEDGER_LEGACY_RECEIPT")
    rows = {}
    for n, key in board["heads"].items():
        row = receipt(board, key, project)
        need(n in issues and n == row["issue"] and row["seq"] <= board["seq"], "LEDGER_HEAD")
        rows[n] = row
    for key, state in board["display_outbox"].items():
        need(key in ledger["events"] and state == "waiting", "DISPLAY_STATE")
    return rows, None


def verify_legacy_step(project, board, child, index, evidence):
    from .issue_store import decode
    for n, h in board["heads"].items():
        matches = index.get((n, project.owner, h), [])
        need(len(matches) == 1, "LEDGER_LEGACY_RECEIPT")
        evidence.add(matches[0])
    if child is None or child["version"] == 4:
        return
    need(board["heads"].keys() <= child["heads"].keys(), "LEDGER_LEGACY_HEAD_REMOVED")
    changed = [(n,h) for n,h in child["heads"].items() if board["heads"].get(n) != h]
    if changed:
        pending = child.get("pending")
        need(len(changed) == 1 and pending and changed[0] ==
             (pending["issue"], sha(pending["body"].encode())), "LEDGER_LEGACY_EDGE")
        row = decode(pending["body"], project)
        need(row["issue"] == pending["issue"] and row["seq"] == child["seq"],
             "LEDGER_LEGACY_EVENT")


def plan(project, rev, board, issues):
    from .issue_store import read_records
    from .durable import owner_receipt_key, migration_records
    need(rev and board["version"] == 3 and board["project"] == project.identity
         and "ledger" not in board and "display_outbox" not in board, "LEDGER_SOURCE")
    rows, missing = read_records(board, issues, project)
    migration_records(board, board)
    need(not missing and not board["active"] and all(
         r["state"] not in ("assigned", "running", "review_wait") and not r.get("quality_pending")
         for r in rows.values()) and all(
         e["state"] not in ("assigned", "running", "publishing")
         and all(f.get("issue") in rows for f in e["findings"])
         for e in board.get("inspection_events", {}).values()) and all(
         f["state"] == "created" and f["issue"] in rows
         for fs in board.get("stream_v1", {}).values() for f in fs.values()), "LEDGER_DRAIN")
    notes = {}
    events = {}
    for n, h in board["heads"].items():
        hits = [c for c in issues[n]["notes"] if c["user"]["login"] == project.owner
                and sha(c["body"].encode()) == h]
        need(len(hits) == 1, "LEDGER_LEGACY_RECEIPT")
        from .issue_store import decode
        notes[n] = []
        for c in issues[n]["notes"]:
            if c["user"]["login"] == project.owner and c["body"].startswith(project.record_marker) and not c["body"].startswith(project.record_marker+"\nWorkflow display v4 "):
                record = decode(c["body"], project)
                need(record["issue"] == n and record["seq"] <= rows[n]["seq"], "LEDGER_LEGACY_RECORD")
                notes[n].append(list(owner_receipt_key(n, c)))
        notes[n].sort()
        need(len(notes[n]) == len({key[3] for key in notes[n]}), "LEDGER_LEGACY_DUPLICATE")
        events[h] = split(rows[n])
    origin = dict(project=project.identity, revision=rev, seq=board["seq"],
                  board_sha256=sha(data(board)), notes=notes)
    return dict(board, version=4, seq=board["seq"] + 1, pending=None,
                transition=sha(data(["ledger-v4", origin]))[:32],
                ledger=dict(origin=origin, events=events), display_outbox={})


def migrate(q, x):
    from . import durable
    need(not q.research_only and q.project.component and q.rev and not q.legacy, "LEDGER_PROJECT")
    durable.verify_migration_history(q.store, (q.rev, q.board, q.issues), audit_legacy=True)
    q.model.verify_source(q.store.api, q.basis)
    proposed = plan(q.project, q.rev, q.board, q.issues)
    if q.project.workflow:
        from .screen_retry import recover
        for n, row in q.rows.items():
            if row["state"] == "ready":
                need(recover(q, n, row) is not None, "LEDGER_LEGACY_SCREEN")
    expected = dict(revision=q.rev, plan_sha256=sha(data(proposed)), writer_stopped=True)
    result = dict(launch=False, run=False, plan=expected, tickets=len(q.rows))
    if not x:
        return result
    need(data(x) == data(expected), "LEDGER_STALE_PLAN")
    q.store.authorize()
    need(data(q.store.snapshot()) == data((q.rev, q.board, q.issues)), "LEDGER_SOURCE_CHANGED")
    q.board = proposed
    q.store.commit(q.rev, q.board)
    return result | dict(migrated=True, seq=proposed["seq"])


def edge(project, rev, old, new, issues):
    if old["version"] != 4:
        need(data(new) == data(plan(project, rev, old, issues)), "LEDGER_MIGRATION_EDGE")
        return
    need(new["version"] == 4 and new["ledger"]["origin"] == old["ledger"]["origin"],
         "LEDGER_ORIGIN_CHANGED")
    before, after = old["ledger"]["events"], new["ledger"]["events"]
    added = set(after) - set(before)
    need(len(added) <= 1 and all(after.get(h) == v for h, v in before.items()), "LEDGER_HISTORY_CHANGED")
    need(new["display_outbox"] == old["display_outbox"] | {h: "waiting" for h in added},
         "LEDGER_DISPLAY_REWRITE")
    heads = old["heads"].copy()
    if added:
        key, = added
        row = receipt(new, key, project)
        need(row["seq"] == new["seq"] and new["display_outbox"].get(key) == "waiting", "LEDGER_EVENT_SEQ")
        heads[row["issue"]] = key
    need(heads == new["heads"], "LEDGER_HEAD_REWRITE")


def witness(store, rev, board, *, write=False):
    """Host-local exact content proof. Never deserialize authority from a callback."""
    need(re.fullmatch("[0-9a-f]{40}", rev) and board["project"] == store.project.identity,
         "LEDGER_WITNESS_ID")
    folder = store.model.root / "ledger-witness-v4"
    if write:
        folder.mkdir(mode=0o700, exist_ok=True)
    need(folder.resolve() == folder and folder.is_dir() and folder.stat().st_uid == os.getuid()
         and folder.stat().st_mode & 0o077 == 0, "LEDGER_WITNESS_DIRECTORY")
    path = folder / rev
    raw = data([store.project.identity, store.project.state_ref, rev, sha(data(board))])
    if write:
        with NamedTemporaryFile(dir=folder) as tmp:
            tmp.write(raw)
            tmp.flush()
            os.fsync(tmp.fileno())
            os.link(tmp.name, path)
            fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    need(path.resolve() == path and path.is_file() and path.read_bytes() == raw, "LEDGER_WITNESS")


def display(project, h, event):
    ticket = event["ticket"]
    a = event["attempt"]
    return (project.record_marker + "\nWorkflow display v4 " + h + "\n"
            + f'#{ticket["issue"]} · {ticket["status"]} · {a["event"]} · {a["seq"]}')


def inputs(issues, board, project, numbers):
    """Exclude only recognized display projections, never old receipt evidence."""
    result = {}
    for n in numbers:
        issue = issues[n]
        notes = []
        for c in issue["notes"]:
            body = c["body"]
            if body.startswith(project.record_marker + "\nWorkflow display v4 ") and c["user"]["login"] == project.owner:
                h = body.split("\n", 2)[1].split()[-1]
                event = board["ledger"]["events"].get(h)
                if event and event["ticket"]["issue"] == n and body == display(project, h, event):
                    continue
            notes.append(c)
        result[n] = {k: issue.get(k) for k in ("number", "title", "body", "state", "locked",
                                              "assignees", "labels", "user")} | {"notes": notes}
    return result


def same_with_display(before, after, board, project):
    """Allow only the addition of exact owner displays on the same v4 tip."""
    if board.get("version") != 4 or before.keys() != after.keys():
        return False
    for n, a in before.items():
        b = after[n]
        if a == b:
            continue
        # A changed timestamp alone, deleted receipt, edited note, reordering
        # or metadata change is not explained by an asynchronous POST.
        if (b["comments"] <= a["comments"] or b["notes"][:len(a["notes"])] != a["notes"]
                or b != dict(a, **{k:b[k] for k in ("notes", "comments", "updated_at") if k in b})
                or inputs(before, board, project, {n}) != inputs(after, board, project, {n})):
            return False
    return True


def verify_inputs(q, post, prior, out, old_issues):
    # Pin the subject, any provided duplicates, the exact comparison cohort
    # and explicit dependencies. Historical evidence is checked independently.
    row = prior or post.active_rows.get(out.get("job_id")) or post.rows.get(out.get("issue"))
    if not row or row.get("role") == "inspection":
        return
    n = row["issue"]
    numbers = {n, *row.get("comparison_issues", [])} if row.get("role") in ("screen","research") else {n}
    from . import research_evidence
    if research_evidence.active(row) and not row.get("initial_comparison_v1"):
        # Full receipts for actual inputs. The pinned title view and extra
        # consulted sources are checked by verify_written on the new head.
        numbers = {n, *row["research_inputs"]["required"]}
    if row.get("duplicate_evidence_v1"):
        numbers.add(row["duplicate_evidence_v1"]["canonical"])
    planning = row.get("planning_dependencies")
    if planning is not None:
        need(planning.get("mode") in ("linked", "strict"), "LEDGER_PLAN_MODE")
        if planning["mode"] == "linked":
            numbers.update(k for k in planning["ids"] if k in old_issues or k in post.issues)
        else:
            numbers.update(row["comparison_issues"])
        # Preserve direct-worker V6's full dependency closure, including
        # reverse links, through worker submission and independent review.
        if (out.get("run") or out.get("grant") or out.get("launch") or out.get("advanced")
                or out.get("quality_pending") or out.get("state") == "review_wait"):
            from .direct_worker import start_valid
            need(start_valid(post,row), "LEDGER_PLAN_DRIFT")
    from .plan_inputs import verify_written
    numbers.update(k for k in verify_written(post,out) if k in old_issues or k in post.issues)
    if not row.get("ticket_study"):
        numbers.update(k for k, v in post.rows.items() if v.get("match") == "duplicate"
                       and v.get("related") == post.project.ticket(n))
    numbers.update(k for k in (row.get("research_guard") or {}).get("dependencies", []) if k in old_issues or k in post.issues)
    need(numbers <= old_issues.keys() and numbers <= post.issues.keys()
         and data(inputs(old_issues, post.board, q.project, numbers)) ==
             data(inputs(post.issues, post.board, q.project, numbers)), "LEDGER_INPUT_CHANGED")


def acknowledged(store, rev=None, board=None, *, publish=False):
    """Pin acknowledged versions independently of an in-memory session cache.

    A witness before the ref CAS does not count. An acknowledged ref may
    never disappear or revert to a v3 board on a cold writer restart.
    """
    folder = store.model.root / "ledger-witness-v4"
    if not folder.is_dir() and not publish:
        return
    need(folder.resolve() == folder and folder.stat().st_uid == os.getuid()
         and folder.stat().st_mode & 0o077 == 0, "LEDGER_WITNESS_DIRECTORY")
    prefix = "ack-" + sha(data([store.project.repository, store.project.state_ref])) + "-"
    if publish:
        path = folder / (prefix + str(board["seq"]))
        try:
            os.link(folder / rev, path)
            fd = os.open(folder, os.O_DIRECTORY | os.O_RDONLY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
        except OSError as exc:
            raise ValueError("LEDGER_ACK_UNKNOWN_RECONCILE") from exc
        return
    seq = max((int(p.name[len(prefix):]) for p in folder.glob(prefix+"*")), default=None)
    if seq is not None:
        need(rev and board and board["version"] == 4 and board["seq"] >= seq, "LEDGER_REF_ROLLBACK")
        if board["seq"] == seq:
            need((folder / (prefix + str(seq))).read_bytes() == (folder / rev).read_bytes(),
                 "LEDGER_REF_FORK")

def quarantine_waiting(q, n, row, payload):
    """Retire the exact inactive artifact, preserving the immutable event."""
    key = q.board["heads"][n]
    if q.board["version"] == 4:
        original = receipt(q.board,key,q.project)
    else:
        # Pre-cutover direct workers may also discover linked drift.
        # Keep v3's exact owner receipt authority until cutover.
        from .issue_store import decode
        from .durable import verify_migration_history
        verify_migration_history(q.store,(q.rev,q.board,q.issues),drained=False,audit_legacy=True)
        matches = [c["body"] for c in q.issues[n]["notes"] if c["user"]["login"] == q.project.owner
                   and sha(c["body"].encode()) == key]
        need(len(matches) == 1, "LEDGER_LEGACY_RECEIPT")
        original = decode(matches[0],q.project)
    need(set(payload) == {"issue","seq","reason"} and row["role"] == "worker"
         and row["worker_job"] == row["job"] and not row.get("quality_pending")
         and data(original) == data(row), "QUARANTINE_HEAD")
    if row.get("patch_sha256"):
        q.store.load_patch(row["patch_sha256"])
    elif row.get("candidate"):
        q.store.verify_candidate(row["candidate"],row["basis"])
    else:
        need(not q.project.component and row.get("released") is True,"QUARANTINE_ARTIFACT")
    q.verify_snapshot()
    return dict(released=True, resources=[], quarantine=dict(
        receipt=key, worker_job=row["worker_job"], patch_sha256=row.get("patch_sha256"),
        candidate=row.get("candidate"), prior_source=row["source"],
        current_source=q.info[n]["source"]))
