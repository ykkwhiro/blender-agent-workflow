"""Drained opt-in to dynamic mesh requests, no existing selector removal."""
import argparse,sys,subprocess
from copy import deepcopy
from .api import data,need
from .project import load
from .issue_store import GitHub
from .block_migration import migrate

from .durable import migration_config

def validate_pair(old,new):
    need(old.component and new.component and "dynamic_v1" in new.model,"DYNAMIC_MIGRATION_SOURCE")
    if "dynamic_v1" in old.model:
        a,b=old.model["dynamic_v1"],new.model["dynamic_v1"]
        need(not a.get("allow_color") and b==dict(a,allow_color=True,max_color_change=b.get("max_color_change",.025)),"DYNAMIC_COLOR_UPGRADE_ONLY")
    expected=deepcopy(old.cfg);expected["model"]["dynamic_v1"]=new.model["dynamic_v1"]
    if "geometry_v1" in old.model:expected["model"]["geometry_v1"]["protected"]=new.model["geometry_v1"]["protected"]
    migration_config(old,new,expected)
    need(data(expected)==data(new.cfg) and old.identity!=new.identity,"NON_DYNAMIC_CONFIG_CHANGE")
def main():
    p=argparse.ArgumentParser(description=__doc__);p.add_argument("--source",required=True);p.add_argument("--target",required=True)
    p.add_argument("--publish",action="store_true");p.add_argument("--old-launcher-stopped",action="store_true");p.add_argument("--expected-plan")
    a=p.parse_args();o,n=load(a.source),load(a.target)
    return migrate(o,n,GitHub(False,o),GitHub(True,n) if a.publish else None,expected=a.expected_plan,stopped=a.old_launcher_stopped,validator=validate_pair,kind="dynamic-v1")
if __name__=="__main__":
    try:print(data(main()).decode())
    except (ValueError,TypeError,KeyError,RuntimeError,OSError,subprocess.SubprocessError) as e:
        print(data(dict(error=str(e),published=None if isinstance(e,RuntimeError) else False,launch=False,run=False)).decode());sys.exit(2)
