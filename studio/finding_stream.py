"""Immediate inspection intake. A running inspection's start receipt stays immutable."""
import secrets

from . import durable, inspection_flow, inspection_inputs
from .api import data, need
from .receipt_repair import content


def pending(q):
    hidden = set()
    for event, rows in q.board.get("stream_v1", {}).items():
        need(event in q.inspections and len(rows) <= q.project.workflow["max_findings"], "STREAM_EVENT")
        for fid, f in rows.items():
            need(fid == f["id"], "STREAM_ID")
            if f["state"] == "created":
                need(set(f) == {"id", "state", "issue"} and f["issue"] in q.board["heads"], "STREAM_HEAD")
                continue
            need(f["state"] == "posting" and q.inspections[event]["state"] == "running"
                 and set(f) == {"id", "title", "body", "marker", "state"}, "STREAM_PENDING")
            content(event, f, f)
            hidden.update(n for n, _ in inspection_flow.markers(q, f))
    return hidden


def readback(q, tip, previous):
    from .dispatch import Queue
    post = Queue(q.store)
    need(post.rev == tip and data(q.board) == data(post.board) and not post.missing, "STREAM_UNCERTAIN")
    durable.verify_migration_history(post.store, (post.rev, post.board, post.issues),
                                     drained=False, expected_parent=previous)
    return post


def intent(q):
    q.store.authorize()
    q.board["seq"] += 1
    q.board["transition"] = secrets.token_hex(16)
    tip = q.store.commit(q.rev, q.board)
    return readback(q, tip, q.rev)


def register(q, event, fid, expected=None):
    from .dispatch import Queue
    f = q.board["stream_v1"][event][fid]
    hits = inspection_flow.markers(q, f)
    need(len(hits) == 1, "STREAM_RECONCILE")
    n, issue = hits[0]
    need(n not in q.board["heads"] and (expected is None or n == expected)
         and issue["number"] == int(n) and issue["user"]["login"] == q.project.owner
         and issue["title"] == f["title"] and issue["body"] == f["body"], "STREAM_RECEIPT")
    q.board["stream_v1"][event][fid] = dict(state="created", id=fid, issue=n)
    d = q.info[n]
    entry = dict(issue=n, job="intake-"+fid, role="screen", state="discovered", thread=None,
                 priority=d["priority"], source=d["source"], basis=q.basis, base=q.basis["commit"],
                 finding_id=fid, inspection_event=event, released=True)
    result = q.save(entry, "intake", {"created_issue": n, "finding_id": fid, "poll": True})
    post = Queue(q.store)
    need(post.rev != q.rev and data(post.board) == data(q.board) and not post.missing
         and post.rows[n] == entry and post.info[n]["source"] == entry["source"]
         and [k for k, _ in inspection_flow.markers(post, f)] == [n], "STREAM_UNCERTAIN")
    durable.verify_migration_history(post.store, (post.rev, post.board, post.issues),
                                     drained=False, expected_parent=q.rev)
    return result


def submit(q, r, x):
    from .dispatch import Queue
    need(set(x) == {"job", "thread", "finding"}, "STREAM_FIELDS")
    event = r["event"]
    f, = inspection_flow.finding_rows(q, r, [x["finding"]])
    fid = f["id"]
    rows = q.board.setdefault("stream_v1", {}).setdefault(event, {})
    if fid in rows:
        old = rows[fid]
        if old["state"] == "created":
            return dict(replayed=True, created_issue=old["issue"], finding_id=fid,
                        launch=False, run=False, seq=q.board["seq"])
        return register(q, event, fid)
    need(len(rows) < q.project.workflow["max_findings"], "FINDINGS_LIMIT")
    need(not inspection_flow.markers(q, f), "STREAM_UNEXPECTED_MARKER")
    q.store.model.verify_source(q.store.api, r["basis"])
    rows[fid] = dict(f, state="posting")
    confirmed = intent(q)
    need(not inspection_flow.markers(confirmed, f), "STREAM_RECONCILE")
    # Recheck the supplied input bytes between the durable intent and POST.
    # A changed file leaves the normal explicit reconciliation path intact.
    inspection_inputs.verify_files(confirmed,confirmed.inspections[event])
    # Only the owner of the fresh CAS may send once. A timeout must be reconciled.
    n = q.store.create_issue(f["title"], f["body"])
    post = Queue(q.store)
    need(post.rev == confirmed.rev and data(post.board) == data(confirmed.board)
         and not post.missing, "STREAM_UNCERTAIN")
    return register(post, event, fid, n)


def reconcile(q, x):
    need(set(x) in ({"event", "id", "seq"}, {"event", "id", "seq", "sender_stopped",
         "confirmed_no_issue_created"}) and x["seq"] == q.board["seq"], "STREAM_REPAIR_FIELDS")
    durable.verify_migration_history(q.store, (q.rev, q.board, q.issues), drained=False)
    event, fid = x["event"], x["id"]
    rows = q.board["stream_v1"][event]
    need(rows[fid]["state"] == "posting", "STREAM_REPAIR_STATE")
    if inspection_flow.markers(q, rows[fid]):
        return register(q, event, fid)
    need(x.get("sender_stopped") is True and x.get("confirmed_no_issue_created") is True,
         "STREAM_RECONCILE")
    del rows[fid]
    post = intent(q)
    return dict(reconciled=True, seq=post.board["seq"], launch=False, run=False)
