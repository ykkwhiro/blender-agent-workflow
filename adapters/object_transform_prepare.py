"""Trusted independent object transform selector preparation.
POLICY map scope -> {data:object name, groups:[...], max_change:n}.
"""
import sys,bpy
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from adapters import blender_blocks as blocks,blender_delta_runner as typed,geometry_guard as guard
from studio.api import data,digest,jsonfile,need
from studio.project import Project,prepared_migration_config
old,basis,selectors,out=map(Path,sys.argv[sys.argv.index("--")+1:]);c,p,sel=map(jsonfile,[old,basis,selectors])
need(digest(bpy.data.filepath)==p["model_sha256"],"ORIGIN_SHA");source=Project(c)
um,dep=blocks.graph()
for scope,req in sel.items():
    need(set(req)=={"data","groups","max_change"} and scope not in c["scopes"],"OBJECT_SCOPE")
    o=bpy.data.objects[req["data"]];blocks.semantic(o)
    spec=dict(req,type="object_transform",indices=[0],dependencies=sorted(blocks.ident(x) for x in blocks.closure(o,dep)))
    typed.item(spec)
    key=scope+":transform";need(key not in c["model"]["resources"],"OBJECT_SCOPE")
    c["model"]["resources"][key]=spec;c["scopes"][scope]=[key]
if "geometry_v1" in c["model"]:
    g=c["model"]["geometry_v1"];sig=guard.signature(c["model"]["resources"],dynamic=c["model"].get("dynamic_v1"))
    need(sig["topo"]==g["topology"],"OBJECT_TOPOLOGY");g["protected"]=guard.fingerprint(sig);guard.verify(c["model"]["resources"],g,c["model"].get("dynamic_v1"))
c=prepared_migration_config(source,c)
with out.open("xb") as f:f.write(data(c))
