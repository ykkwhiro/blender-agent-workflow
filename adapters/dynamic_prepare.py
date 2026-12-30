"""Capture fixed mesh topology and users, not a region/vertex allowlist.
Blender: -P adapters/dynamic_prepare.py -- OLD_CONFIG BASIS POLICY OUTPUT
POLICY: {meshes:[names],max_edit,max_halo,max_rings,max_change,hair_clearance}
"""
import sys,bpy
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from adapters import blender_delta_runner as typed,geometry_guard as guard,dynamic_vertices as dynamic
from studio.api import data,digest,jsonfile,need
from studio.project import Project,prepared_migration_config
cfg,basis,p,output=map(Path,sys.argv[sys.argv.index("--")+1:])
c,o,x=map(jsonfile,[cfg,basis,p]);need(digest(bpy.data.filepath)==o["model_sha256"],"ORIGIN_SHA")
source=Project(c)
previous=c["model"].get("dynamic_v1")
names=x["meshes"];need(type(names) is list and len(names)==len(set(names)),"DYNAMIC_MESH_NAMES")
x["meshes"]={}
for n in names:
 m=bpy.data.meshes[n];x["meshes"][n]={"users":typed.users(m),"topology":typed.hashval(typed.mesh_guard(m))}
if previous:
    need(dynamic.upgraded_policy(previous,x),"DYNAMIC_COLOR_UPGRADE_ONLY")
c["model"]["dynamic_v1"]=x
if "geometry_v1" in c["model"]:
 policy=c["model"]["geometry_v1"];sig=guard.signature(c["model"]["resources"],dynamic=x)
 need(sig["topo"]==policy["topology"],"TOPOLOGY_MISMATCH")
 policy["protected"]=guard.fingerprint(sig)
 guard.verify(c["model"]["resources"],policy,x)
c=prepared_migration_config(source,c)
with output.open("xb") as f:f.write(data(c))
