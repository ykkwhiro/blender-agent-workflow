"""Synthetic packed texture and named surface attributes, never project artwork."""
import bpy,sys
from pathlib import Path
root=Path(sys.argv[sys.argv.index("--")+1])
m=bpy.data.materials["MaterialA"];mesh=bpy.data.meshes["MeshA"]
attr=mesh.attributes.new("AddedTint","FLOAT_COLOR","POINT")
for x in attr.data:x.color=(.2,.3,.4,1)
im=bpy.data.images["Texture"].copy();im.name="NewPacked";im.pack()
tree=bpy.data.node_groups.new("NewShader","ShaderNodeTree")
tree.interface.new_socket(name="Color",in_out="OUTPUT",socket_type="NodeSocketColor")
a=tree.nodes.new("ShaderNodeAttribute");a.attribute_name="AddedTint"
t=tree.nodes.new("ShaderNodeTexImage");t.image=im
mix=tree.nodes.new("ShaderNodeMixRGB");mix.inputs[0].default_value=.4
tree.links.new(a.outputs["Color"],mix.inputs[1]);tree.links.new(t.outputs["Color"],mix.inputs[2])
out=tree.nodes.new("NodeGroupOutput");tree.links.new(mix.outputs[0],out.inputs["Color"])
g=m.node_tree.nodes.new("ShaderNodeGroup");g.node_tree=tree
m.node_tree.links.new(g.outputs["Color"],m.node_tree.nodes["Principled BSDF"].inputs["Base Color"])
# Keep active attributes unchanged so no selection change is needed.
bpy.context.preferences.filepaths.save_version=0
bpy.ops.wm.save_as_mainfile(filepath=str(root/"dependency-candidate.blend"))
