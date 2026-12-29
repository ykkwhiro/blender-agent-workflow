"""Explicit drained workflow role + quality policy migration. Plan-only default."""
import argparse,sys,subprocess
from copy import deepcopy
from .api import data,sha,need
from .project import load
from .issue_store import GitHub
from .durable import migration_config,migration_records,verify_migration_history
from .capacity_migration import checked
from .inspection_flow import append_events
from .quality import check_reference,policy
def prepare(old,new,rev,board,issues):
    need(not old.workflow and new.workflow and old.identity!=new.identity,"WORKFLOW_MIGRATION_DIRECTION")
    expected=deepcopy(old.cfg)
    for k in ("workflow_v1","quality_v1","capacity","total_limit","v2_compatible"):
        expected[k]=new.cfg[k]
    migration_config(old,new,expected)
    need(data(expected)==data(new.cfg) and all(old.capacity[k]==new.capacity[k] for k in old.roles),"NON_WORKFLOW_CHANGE")
    before=checked(old,rev,board,issues)
    target=deepcopy(board)
    target.update(project=new.identity,seq=board["seq"]+1,transition=sha(data([rev,new.identity,board["seq"],"workflow-v1"]))[:32])
    at=max((r.get("at","1970-01-01T00:00:00+00:00") for r in before.rows.values()),default="1970-01-01T00:00:00+00:00")
    append_events(target,new,target["basis"],at)
    history_hash=migration_records(board,target)
    after=checked(new,rev,target,issues)
    need(after.rows==before.rows,"WORKFLOW_LOST_RECORDS")
    summary=dict(expected_ref=rev,basis=board["basis"],before_seq=board["seq"],after_seq=target["seq"],
                 source=old.identity,target=new.identity,board_sha256=sha(data(target)),receipts=len(after.rows),durable_history_sha256=history_hash)
    return target,summary|{"plan_sha256":sha(data(summary))}
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--source",required=True);p.add_argument("--target",required=True)
    p.add_argument("--publish",action="store_true");p.add_argument("--old-launcher-stopped",action="store_true");p.add_argument("--expected-plan")
    a=p.parse_args();old,new=load(a.source),load(a.target)
    r=GitHub(False,old);snap=r.snapshot();verify_migration_history(r,snap);target,plan=prepare(old,new,*snap)
    r.model.verify_source(r.api,target["basis"])
    for c in policy(new)["conditions"]:check_reference(c)
    if not a.publish:return plan|{"published":False}
    need(a.old_launcher_stopped and a.expected_plan==plan["plan_sha256"],"PAUSE_AND_PIN_REQUIRED")
    w=GitHub(True,new);w.authorize();need(r.snapshot()==snap,"SOURCE_CHANGED")
    w.commit(snap[0],target)
    rev,board,issues=w.snapshot();need(rev!=snap[0] and board==target,"UNCERTAIN_READBACK")
    checked(new,rev,board,issues);return plan|{"published":True,"receipt_verified":True}
if __name__=="__main__":
    try:print(data(main()).decode())
    except (ValueError,TypeError,KeyError,OSError,subprocess.SubprocessError) as ex:print(data({"error":str(ex),"launch":False}).decode());sys.exit(2)
