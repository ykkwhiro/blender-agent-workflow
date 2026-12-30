"""Actual Geometry Nodes Set Material, including shader color-coordinate misuse."""
import bpy,sys
from pathlib import Path
root=Path(sys.argv[-1]);bpy.context.preferences.filepaths.save_version=0
for mode in ('evaluated_plain','evaluated_protected'):
 bpy.ops.wm.open_mainfile(filepath=str(root/'seed.blend'),load_ui=False,use_scripts=False)
 ob=bpy.data.objects['Head'];shader=bpy.data.materials['Independent shader']
 g=bpy.data.node_groups.new('Set evaluated material','GeometryNodeTree');g.interface.new_socket(name='Geometry',in_out='INPUT',socket_type='NodeSocketGeometry');g.interface.new_socket(name='Geometry',in_out='OUTPUT',socket_type='NodeSocketGeometry')
 inp=g.nodes.new('NodeGroupInput');out=g.nodes.new('NodeGroupOutput');node=g.nodes.new('GeometryNodeSetMaterial');node.inputs['Material'].default_value=shader;g.links.new(inp.outputs['Geometry'],node.inputs['Geometry']);g.links.new(node.outputs['Geometry'],out.inputs['Geometry'])
 mod=ob.modifiers.new('Actual assignment','NODES');mod.node_group=g
 if mode=='evaluated_protected':
  im=bpy.data.images.new('Temporary',2,2);im.filepath_raw=str(root/'eval.png');im.file_format='PNG';im.save();bpy.data.images.remove(im);im=bpy.data.images.load(str(root/'eval.png'));im.name='Packed evaluated image';im.pack()
  t=shader.node_tree;v=t.nodes.new('ShaderNodeVertexColor');v.layer_name='Tint';tex=t.nodes.new('ShaderNodeTexImage');tex.image=im;t.links.new(v.outputs['Color'],tex.inputs['Vector']);t.links.new(tex.outputs['Color'],t.nodes['Principled BSDF'].inputs['Base Color'])
 bpy.context.view_layer.update();ev=ob.evaluated_get(bpy.context.evaluated_depsgraph_get());m=ev.to_mesh()
 try:assert any(x and x.name==shader.name for x in m.materials)
 finally:ev.to_mesh_clear()
 bpy.ops.wm.save_as_mainfile(filepath=str(root/(mode+'.blend')))
