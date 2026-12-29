"""Trusted configure existing local ID selectors from a verified snapshot.
Run inside Blender: -P adapters/block_prepare.py -- OLD_CFG BASIS SELECTORS OUT_CFG
SELECTORS map scope -> {type, data, groups}; names/closures are observed, not guessed.
"""
import bpy,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from adapters import blender_blocks as blocks,geometry_guard as guard
from studio.api import data,digest,jsonfile,need
from studio.project import Project

def main():
    old,basis,selectors,out=map(Path,sys.argv[sys.argv.index("--")+1:])
    cfg,p,sel=map(jsonfile,[old,basis,selectors])
    need(digest(bpy.data.filepath)==p["model_sha256"],"ORIGIN_SHA")
    Project(cfg)
    um,dep=blocks.graph()
    for scope,s in sel.items():
        need(set(s)=={"type","data","groups"} and s["type"] in blocks.TYPES,"BLOCK_SELECTOR")
        if bpy.data.armatures or bpy.data.actions:need(s["type"]=="material","RIG_TYPED_MATERIAL_ONLY")
        key=scope+":block"
        need(scope not in cfg["scopes"] and key not in cfg["model"]["resources"],"BLOCK_SCOPE_EXISTS")
        obj=blocks.lookup(s)
        s=dict(s,users=sorted(blocks.ident(x) for x in um.get(obj,())),dependencies=sorted(blocks.ident(x) for x in blocks.closure(obj,dep)),
               uv_groups=sorted(blocks.uv_dependencies(obj,um,dep)))
        blocks.block_schema(s);blocks.state(s,um,dep)
        cfg["scopes"][scope]=[key];cfg["model"]["resources"][key]=s
    blocks.model_signature()
    if "geometry_v1" in cfg["model"]:
        policy=cfg["model"]["geometry_v1"]
        sig=guard.signature(cfg["model"]["resources"],dynamic=cfg["model"].get("dynamic_v1"))
        need(sig["topo"]==policy["topology"],"TOPOLOGY_MISMATCH")
        policy["protected"]=guard.fingerprint(sig)
        guard.verify(cfg["model"]["resources"],policy,cfg["model"].get("dynamic_v1"))
    Project(cfg)
    with out.open("xb") as f:f.write(data(cfg))

if __name__=="__main__":main()
