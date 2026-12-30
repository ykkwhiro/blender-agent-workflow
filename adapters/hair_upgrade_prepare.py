"""Replace existing point-only Curves selectors with explicit native Curves scopes.
Input map new_scope -> old_resource_key; old aggregate scopes are trimmed.
All active/ready records must be drained before publishing config.
"""
import sys,bpy
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from adapters import blender_blocks as blocks,geometry_guard as guard
from studio.api import data,digest,jsonfile,need
from studio.project import Project,prepared_migration_config
old,basis,selectors,out=map(Path,sys.argv[sys.argv.index("--")+1:])
cfg,p,sel=map(jsonfile,[old,basis,selectors]);need(digest(bpy.data.filepath)==p["model_sha256"],"ORIGIN_SHA")
source=Project(cfg);res=cfg["model"]["resources"];um,deps=blocks.graph()
need(type(sel) is dict and sel and len(set(sel.values()))==len(sel),"HAIR_UPGRADE_SELECTORS")
for scope,key in sel.items():
    need(scope not in cfg["scopes"] and key in res and res[key]["type"]=="hair_point","HAIR_UPGRADE_TARGET")
    src=res[key];spec={"type":"hair_curves","data":src["data"],"groups":src["groups"]}
    obj=blocks.lookup(spec)
    spec.update(users=sorted(blocks.ident(x) for x in um.get(obj,())),dependencies=sorted(blocks.ident(x) for x in blocks.closure(obj,deps)),
                uv_groups=sorted(blocks.uv_dependencies(obj,um,deps)))
    need(spec["users"]==sorted("Object:"+x for x in src["users"]),"HAIR_UPGRADE_USERS")
    blocks.block_schema(spec);blocks.state(spec,um,deps)
    del res[key]
    for old_scope in list(cfg["scopes"]):
        cfg["scopes"][old_scope]=[k for k in cfg["scopes"][old_scope] if k!=key]
        if not cfg["scopes"][old_scope]:del cfg["scopes"][old_scope]
    newkey=scope+":block";need(newkey not in res,"HAIR_UPGRADE_KEY")
    res[newkey]=spec;cfg["scopes"][scope]=[newkey]
if "geometry_v1" in cfg["model"]:
    policy=cfg["model"]["geometry_v1"];sig=guard.signature(res,dynamic=cfg["model"].get("dynamic_v1"))
    need(sig["topo"]==policy["topology"],"HAIR_UPGRADE_TOPOLOGY");policy["protected"]=guard.fingerprint(sig);guard.verify(res,policy,cfg["model"].get("dynamic_v1"))
cfg=prepared_migration_config(source,cfg)
with out.open("xb") as f:f.write(data(cfg))
