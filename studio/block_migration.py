"""Drained additive material/image capability migration. Plan-only by default."""
import argparse,subprocess,sys
from copy import deepcopy
from . import same_ref
from .api import data,need,sha
from .capacity_migration import checked,prepare
from .issue_store import GitHub
from .project import load
from .durable import migration_config,verify_migration_history
from adapters.blender_blocks import TYPES

def validate_pair(old,new):
    need(old.component and new.component,"COMPONENT_REQUIRED")
    expected=deepcopy(old.cfg)
    added=set(new.model["resources"])-set(old.model["resources"])
    need(added and all(new.model["resources"][k]["type"] in TYPES|{"object_transform"} for k in added),"BLOCK_RESOURCES")
    for k in added:expected["model"]["resources"][k]=new.model["resources"][k]
    for scope in set(new.scopes)-set(old.scopes):
        need(set(new.scopes[scope]).issubset(added),"NEW_SCOPE_ONLY")
        expected["scopes"][scope]=new.scopes[scope]
    if "geometry_v1" in old.model:
        expected["model"]["geometry_v1"]["protected"]=new.model["geometry_v1"]["protected"]
    migration_config(old,new,expected)
    need(data(expected)==data(new.cfg) and old.identity!=new.identity,"NON_ADDITIVE_BLOCK_CONFIG")

def migrate(old,new,reader,writer=None,*,expected=None,stopped=False,validator=validate_pair,kind="block-v1"):
    snapshot=reader.snapshot()
    verify_migration_history(reader,snapshot,audit_legacy=old.workflow)
    before=checked(old,*snapshot)
    need(all(x["state"] in ("reviewed","held","duplicate") for x in before.rows.values()),"DRAIN_REQUIRED")
    after,plan=prepare(old,new,*snapshot,validator=validator,kind=kind)
    basis=after["basis"]
    reader.model.verify_source(reader.api,basis)
    if "geometry_v1" in old.model:reader.model.protected=snapshot[1].get("protected",old.model["geometry_v1"]["protected"])
    reader.delta().preflight(basis)
    probe=GitHub(False,new)
    summary=probe.delta().preflight(basis)
    if "geometry_v1" in new.model:after["protected"]=new.model["geometry_v1"]["protected"]
    target=checked(new,snapshot[0],after,snapshot[2])
    need(target.rows==before.rows,"RECORD_MISMATCH")
    plan.pop("plan_sha256")
    plan["board_sha256"]=sha(data(after));plan["preflight"]=summary
    plan["plan_sha256"]=sha(data(plan))
    if writer is None:return dict(plan,published=False)
    need(stopped and expected==plan["plan_sha256"],"PAUSE_AND_PIN_REQUIRED")
    writer.authorize()
    need(reader.snapshot()==snapshot,"SOURCE_CHANGED")
    writer.model.verify_source(writer.api,basis)
    same_ref.preflight(new,after)
    try:
        tip=writer.commit(snapshot[0],after)
        rev,b,issues=writer.snapshot()
        need(rev!=snapshot[0] and b==after,"READBACK_MISMATCH")
        need(checked(new,rev,b,issues).rows==before.rows,"RECORD_MISMATCH")
        same_ref.seal(old,new,writer,snapshot,tip,(rev,b,issues),plan,expected)
        return dict(plan,published=True,receipt_verified=True,published_ref=rev)
    except Exception as exc:raise RuntimeError("UNCERTAIN_PUBLICATION_CHECK_REF_BEFORE_RETRY") from exc

def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument("--source",required=True);p.add_argument("--target",required=True)
    p.add_argument("--publish",action="store_true");p.add_argument("--old-launcher-stopped",action="store_true");p.add_argument("--expected-plan")
    a=p.parse_args();old,new=load(a.source),load(a.target)
    return migrate(old,new,GitHub(False,old),GitHub(True,new) if a.publish else None,expected=a.expected_plan,stopped=a.old_launcher_stopped)
if __name__=="__main__":
    try: print(data(main()).decode())
    except (ValueError,TypeError,KeyError,IndexError,AttributeError,RuntimeError,OSError,subprocess.SubprocessError) as exc:
        print(data(dict(error=str(exc),published=None if isinstance(exc,RuntimeError) else False,launch=False,run=False)).decode());sys.exit(2)
