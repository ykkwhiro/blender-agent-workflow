"""Self-contained synthetic Blender test for shared shader dependencies and multi-user refs."""
import bpy,sys,tempfile
from pathlib import Path
sys.path.insert(0,str(Path(__file__).resolve().parents[1]))
from adapters import blender_blocks as b
from studio.api import data,sha
# use factory cube with two existing local materials sharing a group; two mesh
# users of mat A test all-user native relink. Geometry unchanged.
bpy.ops.wm.read_factory_settings(use_empty=True)
bpy.ops.mesh.primitive_cube_add()
o=bpy.context.object;o.name="FixtureA";o.data.name="MeshA"
bpy.ops.mesh.primitive_cube_add(location=(2,0,0))
q=bpy.context.object;q.name="FixtureB";q.data.name="MeshB"
g=bpy.data.node_groups.new("Shared shader","ShaderNodeTree")
g.interface.new_socket(name="Color",in_out="OUTPUT",socket_type="NodeSocketColor")
n=g.nodes.new("ShaderNodeRGB");out=g.nodes.new("NodeGroupOutput");g.links.new(n.outputs[0],out.inputs[0])
def mat(name):
 m=bpy.data.materials.new(name);m.use_nodes=True
 t=m.node_tree;z=t.nodes.new("ShaderNodeGroup");z.node_tree=g
 t.links.new(z.outputs[0],t.nodes["Principled BSDF"].inputs["Base Color"])
 return m
a=mat("Fixture material");other=mat("Other material")
o.data.materials.append(a);q.data.materials.append(a);q.data.materials.append(other)
um,dep=b.graph();spec={"type":"material","data":a.name,"users":sorted(b.ident(x) for x in um[a]),"dependencies":sorted(b.ident(x) for x in b.closure(a,dep)),"groups":["fixture"],"uv_groups":[]};b.block_schema(spec)
with tempfile.TemporaryDirectory() as tmp:
 p=Path(tmp)/"base.blend";bpy.ops.wm.save_as_mainfile(filepath=str(p))
 immutable=b.model_signature(["material:Fixture material"])
 a.node_tree.nodes["Principled BSDF"].inputs["Roughness"].default_value=.3
 value=b.export(spec)
 bpy.ops.wm.open_mainfile(filepath=str(p),load_ui=False,use_scripts=False)
 b.replace(spec,value)
 print("LIBS",[(x.name,x.filepath,x.users) for x in bpy.data.libraries],"paths",bpy.utils.blend_paths(absolute=False,packed=False,local=False))
 assert b.model_signature(["material:Fixture material"])==immutable
 assert bpy.data.meshes["MeshA"].materials[0]==bpy.data.meshes["MeshB"].materials[0]
 assert bpy.data.materials["Fixture material"].node_tree.nodes["Group"].node_tree==bpy.data.node_groups["Shared shader"]
 assert bpy.data.materials["Other material"].node_tree.nodes["Group"].node_tree==bpy.data.node_groups["Shared shader"]
 print("PASS shared shader and material multi-user native remap")
