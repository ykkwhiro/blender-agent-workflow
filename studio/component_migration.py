"""Plan a drained whole-blend -> component migration. Default is strictly read-only.
Publish only with explicit operator approval and old orchestrator stopped.
"""
import argparse,sys
from .api import data,need,sha
from .project import load
from .issue_store import GitHub,read_records
from .durable import verify_migration_history,migration_records,endpoints

def prepare(source,target,rev,board,issues):
    need(not source.component and target.component,"MIGRATION_STRATEGY")
    need(source.repository==target.repository and source.owner==target.owner
         and source.record_marker==target.record_marker and source.record_label==target.record_label
         and source.ticket_prefix==target.ticket_prefix and source.state_ref!=target.state_ref,
         "MIGRATION_CONFIG")
    need(rev and board["version"]==3 and board["project"]==source.identity and not board["active"],"MIGRATION_DRAIN_SOURCE")
    rows,missing=read_records(board,issues,source)
    need(not missing and all(r["state"] not in ("assigned","running","review_wait") for r in rows.values()),"MIGRATION_DRAIN_REVIEW")
    need(board["basis"]==target.model["seed"],"MIGRATION_BASIS_MISMATCH")
    origin=dict(kind="component-separate-ref-v1",source_ref=source.state_ref,
                source_revision=rev,source_project=source.identity,source_board_sha=sha(data(board)),
                source_seq=board["seq"],target_project=target.identity)
    new=board|{"project":target.identity,"active":{},"migration_origin_v1":origin}
    migration_records(board,new)
    if board.get("durable_runtime_v1"):
        need(endpoints(target)=={a:dict(e,project=target.identity) for a,e in endpoints(source).items()},
             "DURABLE_MIGRATION_ENDPOINT_CHANGED")
    need(all(e["state"] not in ("assigned","running","publishing")
             for e in board.get("inspection_events",{}).values()),"MIGRATION_DRAIN_INSPECTIONS")
    return {"expected_source_ref":rev,"board":new,"migrated_records":len(rows),
            "revalidate_ready":sorted(n for n,r in rows.items() if r["state"]=="ready"),
            "old_launcher_must_be_stopped":True,"new_state_ref":target.state_ref,
            "plan_sha256":sha(data(new))}
def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",required=True);p.add_argument("--target",required=True)
    p.add_argument("--publish",action="store_true");p.add_argument("--old-launcher-stopped",action="store_true")
    a=p.parse_args()
    source=load(a.source);target=load(a.target)
    old=GitHub(False,source);new=GitHub(a.publish,target)
    rev,b,issues=old.snapshot()
    verify_migration_history(old,(rev,b,issues))
    plan=prepare(source,target,rev,b,issues)
    new.model.verify_source(new.api,b["basis"])
    plan["preflight"]=new.delta().preflight(b["basis"])
    need(new.board()[0] is None,"MIGRATION_TARGET_EXISTS")
    if a.publish:
        need(a.old_launcher_stopped,"STOP_OLD_LAUNCHER_FIRST")
        new.authorize()
        check=old.snapshot()
        need(check==(rev,b,issues),"SOURCE_CHANGED")
        new.commit(None,plan["board"])
        actual,accepted=new.board()
        need(actual and accepted==plan["board"],"MIGRATION_UNCERTAIN")
        plan["published_ref"]=actual
    return plan|{"published":a.publish}
if __name__=="__main__":
    try:print(data(main()).decode())
    except (ValueError,OSError,KeyError,TypeError) as e:
        print(data({"error":str(e),"published":False}).decode())
        sys.exit(2)
