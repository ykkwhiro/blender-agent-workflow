"""Trusted Blender capability probe for additive migration, read-only."""
import bpy,sys
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from adapters import blender_blocks as blocks, blender_delta_runner as typed, legacy_curve_points as legacy
from studio.api import data,need,jsonfile
req=jsonfile(sys.argv[sys.argv.index("--")+1])
rigged=bool(bpy.data.armatures or bpy.data.actions)
policy=req["dynamic"]
# Dynamic/native typed transactions need the full immutable audit. An
# unsupported rig or external asset is not newly declared usable here.
if policy or any(s["type"] in blocks.TYPES|{legacy.TYPE} for s in req["resources"].values()):
    blocks.model_signature()
if any(req["resources"][k]["type"]==legacy.TYPE for k in req["added"]):
    # Do not enable a new Curve lane on a model whose additional Object or
    # evaluated-mesh dependency proof cannot be constructed.
    legacy.object_signatures()
    legacy.mesh_dependency_state()
checked={}
for k in req["added"]:
    s=req["resources"][k];t=s["type"]
    need(not rigged or t=="material","RIG_TYPED_MATERIAL_ONLY")
    if t=="color":
        mesh=bpy.data.meshes.get(s["data"])
        need(mesh is not None and s["attribute"] not in blocks.coordinate_attributes(mesh),"COLOR_COORDINATE_PROTECTED")
    checked[k]=typed.inspect({k:s})[k]["guard"]
meshes={}
if policy:
    need(not rigged or not policy.get("allow_color"),"RIG_TYPED_VERTEX_ONLY")
    for name,expect in policy["meshes"].items():
        m=bpy.data.meshes.get(name)
        need(m is not None and m.library is None and not m.override_library,"DYNAMIC_MESH_REQUIRED")
        actual=dict(users=typed.users(m),topology=typed.hashval(typed.mesh_guard(m)))
        need(actual==expect,"DYNAMIC_MESH_IDENTITY")
        typed.shape_chain(m)
        meshes[name]=actual
Path(req["receipt"]).write_bytes(data(dict(added_guards=checked,dynamic_meshes=meshes,rigged=rigged)))
