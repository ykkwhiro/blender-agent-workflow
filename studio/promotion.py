"""Positive publication proof for a host working-basis transition.

The new state commit is the intent. Publishing its ref, receiving a ref ACK,
or reading the same tip later cannot by itself authorize the candidate.
Only the writer that passed the post-CAS checks may publish the local seal.
"""
import os
from tempfile import NamedTemporaryFile

from .api import data, need, sha


def stage(q, n):
    b = q.board
    b["basis_review_v1"] = dict(parent=q.rev, issue=n, receipt=b["heads"][n],
                                seq=b["seq"], previous=q.basis,
                                previous_at=b.get("basis_updated_at"))


def decision(q, value=None):
    from .ledger import witness
    witness(q.store, q.rev, q.board)
    folder = q.model.root / "ledger-witness-v4"
    path = folder / ("promotion-" + q.rev)
    key = [q.project.identity, q.project.state_ref, q.rev, sha(data(q.board))]
    if value is not None:
        # Confirmation and compensating rollback race for the same immutable
        # decision. No rename-overwrite and no check-then-delete window.
        with NamedTemporaryFile(dir=folder) as f:
            f.write(data([key,value]))
            f.flush()
            os.fsync(f.fileno())
            try:
                os.link(f.name,path)
            except FileExistsError:
                pass
            fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY)
            try:
                os.fsync(fd)
            finally:
                os.close(fd)
    if not path.exists():
        return None
    need(path.resolve() == path and path.is_file(), "PROMOTION_DECISION_PATH")
    raw = path.read_bytes()
    for outcome in ("verified","quarantine"):
        if raw == data([key,outcome]):
            return outcome
    raise ValueError("PROMOTION_DECISION_INVALID")


def pending(q):
    b = q.board
    entry = b.get("basis_review_v1")
    if not entry or entry.get("repair_seq",entry["seq"]) != b["seq"]:
        return None
    row = q.rows[entry["issue"]]
    need(entry["receipt"] == b["heads"][entry["issue"]] and row["seq"] == entry["seq"]
         and row["state"] == "reviewed" and row["candidate"] == q.basis
         and row["basis"] == entry["previous"], "PROMOTION_BINDING")
    if decision(q) == "verified":
        return None
    return dict(entry, revision=q.rev, candidate=q.basis, operation="restore_previous")


def verify_artifact(q, parent):
    plan = q.pending_promotion
    need(plan and plan["parent"] == parent, "PROMOTION_PARENT")
    row = q.rows[plan["issue"]]
    q.model.verify_source(q.store.api,row["basis"])
    q.model.verify_source(q.store.api,row["candidate"],row["basis"])
    if row.get("patch_sha256"):
        q.store.load_patch(row["patch_sha256"])
    if q.project.cfg.get("quality_v1"):
        from .quality import check
        check(q.project, row["quality_receipt"], row["basis"], row["candidate"], row["job"])


def confirm(q, parent):
    plan=q.pending_promotion
    need(plan and plan["parent"]==parent and not q.missing and "repair_seq" not in plan,
         "PROMOTION_PARENT")
    need(decision(q, "verified") == "verified", "PROMOTION_RECONCILING")


def recover(q, payload):
    plan = q.pending_promotion
    need(plan and data(payload) == data(plan) and not q.research_only, "STALE_PROMOTION_PLAN")
    need(not q.missing,"PENDING_COMMENT")
    q.store.authorize()
    chain = q.store.state_history(q.rev)
    rev, current, parent = next(chain)
    need(rev==plan["revision"] and current==q.board,"PROMOTION_RECOVERY_PARENT")
    # A v3 comment repair serializes the exact same receipt with an extra
    # ref CAS. Walk only those repair edges, never a new basis or job.
    while current["seq"]>plan["seq"]:
        rev,older,ancestor=next(chain)
        entry=older.get("basis_review_v1") or {}
        expected=dict(older,seq=older["seq"]+1,transition=current["transition"],
                      basis_review_v1=dict(entry,repair_seq=current["seq"]))
        need(current["version"]==3 and rev==parent and current==expected,"PROMOTION_REPAIR_CHAIN")
        current,parent=older,ancestor
    need(parent==plan["parent"],"PROMOTION_RECOVERY_PARENT")
    rev, old, _ = next(chain)
    need(rev == parent and old["basis"] == plan["previous"] and old["seq"]+1 == plan["seq"],
         "PROMOTION_RECOVERY_BASIS")
    n = plan["issue"]
    row = q.rows[n]
    q.model.verify_source(q.store.api, old["basis"])
    q.verify_snapshot()
    need(decision(q, "quarantine") == "quarantine", "PROMOTION_ALREADY_VERIFIED")
    restored={}
    if old["project"]!=q.board["project"]:
        from .whole_dependency_migration import restore_config
        restored["project"]=restore_config(q,old,row)
    # Preserve callback evidence and every historical receipt. Only the
    # unreachable inspection events of the unconfirmed child are retired.
    for field in ("basis", "basis_updated_at", "protected", "inspection_events", "basis_review_v1"):
        if field in old:
            q.board[field] = old[field]
        else:
            q.board.pop(field, None)
    q.basis = old["basis"]
    held = dict(issue=n, job=row["job"], role="review", state="held", released=True,
                resources=[], source=row["source"], reason="Unconfirmed promotion quarantined",
                quarantine=plan)
    return q.save(held,"promotion_quarantine",dict(reconciled=True, basis=q.basis,
                  released=True, advanced=False, adopted=False, merged=False, **restored))


def effective_basis(q):
    """The raw board may describe the unconfirmed side of a ref CAS."""
    return q.pending_promotion["previous"] if q.pending_promotion else q.basis


def unpublished(q):
    """Review receipts which must never be presented as achievements."""
    hidden={e["artifact"]["quarantine"]["receipt"]
            for e in q.board.get("ledger",{}).get("events",{}).values()
            if e["attempt"]["event"]=="promotion_quarantine"}
    hidden.update(row["quarantine"]["receipt"] for row in q.rows.values()
                  if row.get("event")=="promotion_quarantine")
    if q.pending_promotion:
        hidden.add(q.pending_promotion["receipt"])
    return hidden


def publishable(q,row):
    """A *current* achievement requires both the sealed basis and live inputs."""
    from .plan_inputs import current
    if (not row or row.get("state")!="reviewed" or row.get("verdict")!="pass"
            or row.get("candidate")!=effective_basis(q) or not current(q,row)):
        return False
    if q.pending_promotion:return False
    if q.board["version"]!=4:
        return True
    entry=q.board.get("basis_review_v1")
    return bool(entry and not q.pending_promotion and entry["issue"]==row["issue"]
                and entry["seq"]==row["seq"] and entry["receipt"]==q.board["heads"][row["issue"]]
                and entry["receipt"] not in unpublished(q))
