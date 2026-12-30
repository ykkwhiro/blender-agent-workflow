"""Trusted configure existing local ID selectors from a verified snapshot.
Run inside Blender: -P adapters/block_prepare.py -- OLD_CFG BASIS SELECTORS OUT_CFG
SELECTORS map scope -> {type, data, groups}; legacy Curve adds indices/max_change/max_radius_change and optional anchor_mode. Existing legacy scopes can request {type,data,upgrade_reads:true}. Names/closures are observed, not guessed.
"""
import bpy,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from adapters import blender_blocks as blocks,geometry_guard as guard,legacy_curve_points as legacy
from studio.api import data,digest,jsonfile,need
from studio.project import Project,prepared_migration_config

def main():
    old,basis,selectors,out=map(Path,sys.argv[sys.argv.index("--")+1:])
    cfg,p,sel=map(jsonfile,[old,basis,selectors])
    need(digest(bpy.data.filepath)==p["model_sha256"],"ORIGIN_SHA")
    source=Project(cfg)
    um,dep=blocks.graph()
    for scope,s in sel.items():
        if bpy.data.armatures or bpy.data.actions:need(s["type"]=="material","RIG_TYPED_MATERIAL_ONLY")
        if s.get("type")==legacy.TYPE and s.get("upgrade_reads") is True:
            need(set(s)=={"type","data","upgrade_reads"} and scope in cfg["scopes"] and len(cfg["scopes"][scope])==1,"LEGACY_UPGRADE_SCOPE")
            key=cfg["scopes"][scope][0];old=cfg["model"]["resources"][key]
            need(old["type"]==legacy.TYPE and old["data"]==s["data"] and "read_resources" not in old,"LEGACY_UPGRADE_SCOPE")
            cfg["model"]["resources"][key]=legacy.with_reads(old);continue
        key=scope+":block"
        need(scope not in cfg["scopes"] and key not in cfg["model"]["resources"],"BLOCK_SCOPE_EXISTS")
        if s.get("type")==legacy.TYPE:
            s=legacy.prepare_spec(s);legacy.object_signatures();legacy.mesh_dependency_state()
        else:
            need(set(s)=={"type","data","groups"} and s["type"] in blocks.TYPES,"BLOCK_SELECTOR")
            obj=blocks.lookup(s)
            s=dict(s,users=sorted(blocks.ident(x) for x in um.get(obj,())),dependencies=sorted(blocks.ident(x) for x in blocks.closure(obj,dep)),
                   uv_groups=sorted(blocks.uv_dependencies(obj,um,dep)))
            blocks.block_schema(s);blocks.state(s,um,dep)
        cfg["scopes"][scope]=[key];cfg["model"]["resources"][key]=s
    blocks.model_signature()
    legacy.validate_selector_set(cfg["model"]["resources"])
    if "geometry_v1" in cfg["model"]:
        policy=cfg["model"]["geometry_v1"]
        sig=guard.signature(cfg["model"]["resources"],dynamic=cfg["model"].get("dynamic_v1"))
        need(sig["topo"]==policy["topology"],"TOPOLOGY_MISMATCH")
        policy["protected"]=guard.fingerprint(sig)
        guard.verify(cfg["model"]["resources"],policy,cfg["model"].get("dynamic_v1"))
    cfg=prepared_migration_config(source,cfg)
    with out.open("xb") as f:f.write(data(cfg))

if __name__=="__main__":main()
