"""Drained native Curves replacement migration. Reject unrelated changes."""
import sys,argparse,subprocess
from copy import deepcopy
from .api import data,need
from .project import load
from .block_migration import migrate
from .issue_store import GitHub
from .durable import migration_config

def validate_pair(old,new):
    need(old.component and new.component,"COMPONENT_ONLY")
    expected=deepcopy(old.cfg);a=old.model["resources"];b=new.model["resources"]
    dropped=set(a)-set(b);added=set(b)-set(a)
    need(dropped and len(dropped)==len(added),"HAIR_UPGRADE_COUNT")
    need(all(a[k]["type"]=="hair_point" for k in dropped) and all(b[k]["type"]=="hair_curves" for k in added),"HAIR_UPGRADE_TYPE")
    for k in dropped:
        same=[x for x in added if b[x]["data"]==a[k]["data"]]
        need(len(same)==1 and b[same[0]]["groups"]==a[k]["groups"] and b[same[0]]["users"]==sorted("Object:"+x for x in a[k]["users"]),"HAIR_UPGRADE_MAPPING")
        del expected["model"]["resources"][k]
    for scope in list(expected["scopes"]):
        expected["scopes"][scope]=[k for k in expected["scopes"][scope] if k not in dropped]
        if not expected["scopes"][scope]:del expected["scopes"][scope]
    for k in added:
        scope=k.removesuffix(":block");need(scope not in old.scopes and k==scope+":block","HAIR_UPGRADE_SCOPE")
        expected["model"]["resources"][k]=b[k];expected["scopes"][scope]=[k]
    if "geometry_v1" in old.model:expected["model"]["geometry_v1"]["protected"]=new.model["geometry_v1"]["protected"]
    migration_config(old,new,expected)
    need(data(expected)==data(new.cfg),"NON_HAIR_UPGRADE_CHANGE")
def main():
    p=argparse.ArgumentParser();p.add_argument("--source",required=True);p.add_argument("--target",required=True)
    p.add_argument("--publish",action="store_true");p.add_argument("--old-launcher-stopped",action="store_true");p.add_argument("--expected-plan")
    a=p.parse_args();o,n=load(a.source),load(a.target)
    return migrate(o,n,GitHub(False,o),GitHub(True,n) if a.publish else None,expected=a.expected_plan,stopped=a.old_launcher_stopped,validator=validate_pair,kind="hair-upgrade-v1")
if __name__=="__main__":
    try:print(data(main()).decode())
    except (ValueError,TypeError,KeyError,RuntimeError,OSError,subprocess.SubprocessError) as e:print(data(dict(error=str(e),published=None if isinstance(e,RuntimeError) else False,launch=False,run=False)).decode());sys.exit(2)
