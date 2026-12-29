"""Generic shared immutable Mesh data, material and object replacement."""
import sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
import bpy
from adapters import blender_blocks as b
from studio.api import data,sha
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add();a=bpy.context.object;a.name="MeshNative";a.data.name="SharedMesh"
m=bpy.data.materials.new("SharedMaterial");m.use_nodes=True;a.data.materials.append(m)
peer=bpy.data.objects.new("Peer",a.data);peer.location=(2,0,0);bpy.context.collection.objects.link(peer)
bpy.context.view_layer.update()
um,dep=b.graph()
spec=dict(type="object",data=a.name,users=sorted(b.ident(x) for x in um.get(a,())),dependencies=sorted(b.ident(x) for x in b.closure(a,dep)),groups=["native"],uv_groups=sorted(b.uv_dependencies(a,um,dep)))
b.block_schema(spec)
with tempfile.TemporaryDirectory() as t:
 p=Path(t)/"base.blend";bpy.ops.wm.save_as_mainfile(filepath=str(p))
 prot=b.model_signature(["object:MeshNative"])
 a.location.x=.15;bpy.context.view_layer.update();v=b.export(spec)
 bpy.ops.wm.open_mainfile(filepath=str(p),load_ui=False,use_scripts=False)
 b.replace(spec,v)
 assert b.model_signature(["object:MeshNative"])==prot
 assert bpy.data.objects["MeshNative"].data==bpy.data.objects["Peer"].data
 assert bpy.data.objects["MeshNative"].data.materials[0]==bpy.data.materials["SharedMaterial"]
 print("PASS shared Mesh and Material retained by native object replacement",spec,flush=True)
