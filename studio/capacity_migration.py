"""Drained, same-ref worker capacity migration. Read only by default."""
import argparse
import re
import subprocess
import sys
from copy import deepcopy
from types import SimpleNamespace

from . import same_ref
from .api import data, need, sha
from .dispatch import Queue
from .durable import migration_config,migration_records,verify_migration_history
from .issue_store import GitHub
from .project import load


def validate_pair(old, new):
    need(old.component and new.component, "COMPONENT_ONLY")
    a, b = old.capacity["worker"], new.capacity["worker"]
    need(a!=b, "CAPACITY_DIRECTION")
    small,large=(old,new) if a<b else (new,old)
    n=large.capacity["worker"]-small.capacity["worker"]
    expected=deepcopy(small.cfg)
    expected["capacity"]["worker"]=large.capacity["worker"]
    expected["total_limit"]=small.total_limit+n
    need(large.worker_ids[:len(small.worker_ids)]==small.worker_ids,"NON_CAPACITY_CHANGE")
    expected["worker_ids"]+=large.worker_ids[len(small.worker_ids):]
    migration_config(small,large,expected)
    # Compare the complete config, including values omitted by Project.identity.
    need(data(large.cfg) == data(expected) and small.identity != large.identity,
         "NON_CAPACITY_CHANGE")


def checked(project, rev, board, issues):
    need(rev and re.fullmatch("[0-9a-f]{40}", rev) and board["version"] == 3
         and board["project"] == project.identity, "WRONG_STATE")
    need(type(board["seq"]) is int and board["seq"] >= 0, "BAD_SEQ")
    need(board["active"] == {}, "DRAIN_ACTIVE")
    from .basis import ModelBasis
    queue = Queue(SimpleNamespace(project=project,model=ModelBasis(project), snapshot=lambda: (rev,board,issues)))
    need(not queue.pending_promotion,"PROMOTION_RECONCILE_REQUIRED")
    need(not queue.missing, "MISSING_RECEIPT")
    need(not queue.active_rows and not any(r["state"]=="publishing" for r in queue.inspections.values()),"DRAIN_INSPECTIONS")
    need(not queue.reserved and all(r["state"] not in ("assigned","running","review_wait")
                                    for r in queue.rows.values()), "DRAIN_REVIEW")
    for n,h in board["heads"].items():
        links = [c for c in issues[n]["notes"] if (c.get("user") or {}).get("login")==project.owner
                 and sha(c["body"].encode()) == h]
        need(len(links)==1 and queue.rows[n]["seq"] <= board["seq"], "INVALID_RECEIPT")
    pending = board["pending"]
    if pending is not None:
        need(board["heads"].get(pending["issue"]) == sha(pending["body"].encode()),
             "PENDING_MISMATCH")
    return queue


def prepare(old, new, rev, board, issues, *, validator=validate_pair, kind="capacity-v1"):
    validator(old,new)
    before = checked(old,rev,board,issues)
    after = deepcopy(board)
    after.update(project=new.identity, seq=board["seq"]+1,
                 transition=sha(data([kind,rev,new.identity,board["seq"]]))[:32])
    same_ref.bind(old,new,rev,board,after,issues,kind)
    history_hash=migration_records(board,after)
    target = checked(new,rev,after,issues)
    need(target.rows == before.rows and target.reserved == before.reserved, "LOST_RECORDS")
    status = target.status()
    summary = dict(ref=old.state_ref, expected_ref=rev, source_seq=board["seq"],
                   target_seq=after["seq"], source_identity=old.identity, target_identity=new.identity,
                   source_config=sha(data(old.cfg)), target_config=sha(data(new.cfg)),
                   basis=board["basis"], active=0, reservations=0, receipts_verified=len(target.rows),
                   durable_history_sha256=history_hash,heads_sha256=sha(data(board["heads"])), records_sha256=sha(data(target.rows)),
                   pending_sha256=sha(data(board["pending"])), discovery_sha256=sha(data(before.info)),
                   board_sha256=sha(data(after)), capacity=new.capacity, worker_ids=new.worker_ids,
                   ready_backlog=new.ready_backlog, total_limit=new.total_limit,
                   effective_max=status["effective_max"], next=status["next"])
    return after, summary | {"plan_sha256":sha(data(summary))}


def migrate(old,new,reader,writer=None,*,stopped=False,expected=None):
    validate_pair(old,new)
    if writer is not None:
        need(stopped and expected, "PAUSE_AND_PIN_REQUIRED")
    snapshot=reader.snapshot()
    verify_migration_history(reader,snapshot,audit_legacy=old.workflow)
    after, plan=prepare(old,new,*snapshot)
    if writer is not None:
        need(plan["plan_sha256"] == expected, "STALE_PLAN")
    reader.model.verify_source(reader.api,after["basis"])
    reader.delta().preflight(after["basis"])
    if writer is None:
        return dict(plan,published=False)
    writer.authorize()
    latest=reader.snapshot()
    need(latest == snapshot, "SOURCE_CHANGED")
    writer.model.verify_source(writer.api,after["basis"])
    # Existing GitHub.commit sets the expected tip as sole parent and force=false.
    # Once commit is attempted, loss of the response is never a safe retry signal.
    same_ref.preflight(new,after)
    try:
        tip=writer.commit(snapshot[0],after)
        rev,b,issues=writer.snapshot()
        need(rev != snapshot[0] and b==after, "READBACK_MISMATCH")
        verified=checked(new,rev,b,issues)
        need(sha(data(verified.rows))==plan["records_sha256"], "RECORD_MISMATCH")
        same_ref.seal(old,new,writer,snapshot,tip,(rev,b,issues),plan,expected)
        return dict(plan,published=True,receipt_verified=True,published_ref=rev)
    except Exception as exc:
        raise RuntimeError("UNCERTAIN_PUBLICATION_CHECK_REF_BEFORE_RETRY") from exc


def main():
    cli=argparse.ArgumentParser(description=__doc__)
    cli.add_argument("--source",required=True)
    cli.add_argument("--target",required=True)
    cli.add_argument("--publish",action="store_true")
    cli.add_argument("--old-launcher-stopped",action="store_true")
    cli.add_argument("--expected-plan")
    a=cli.parse_args()
    old,new=load(a.source),load(a.target)
    return migrate(old,new,GitHub(False,old),GitHub(True,new) if a.publish else None,
                   stopped=a.old_launcher_stopped,expected=a.expected_plan)


if __name__=="__main__":
    try:
        print(data(main()).decode())
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,RuntimeError,
            OSError,subprocess.SubprocessError) as e:
        print(data(dict(error=str(e),published=None if isinstance(e,RuntimeError) else False,
                        launch=False,run=False)).decode())
        sys.exit(2)
